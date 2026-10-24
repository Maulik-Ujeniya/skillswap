from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import CreditTransaction, Wallet
from .services import confirm_completion
from .tests import CreditFixtures


class WalletPresentationTests(CreditFixtures, TestCase):
    def setUp(self):
        self.url = reverse("credits:wallet")
        self.client.force_login(self.sender)

    def settle(self, skill, hours):
        session = self.ended(skill=skill, hours=hours)
        confirm_completion(session_id=session.pk, actor=self.sender)
        confirm_completion(session_id=session.pk, actor=self.recipient)
        return session

    def test_real_balance_signed_activity_order_and_read_only_rendering(self):
        self.settle(self.offered, 2)
        self.settle(self.requested, 1)
        before = [list(model.objects.order_by("pk").values()) for model in [Wallet, CreditTransaction]]
        response = self.client.get(self.url)
        self.assertContains(response, "Available balance: 6 credits")
        self.assertContains(response, "3 transactions")
        self.assertContains(response, 'class="wl-entry wl-positive"', count=2)
        self.assertContains(response, 'class="wl-entry wl-negative"', count=1)
        self.assertContains(response, "<strong>+2</strong>", html=True)
        self.assertContains(response, "<strong>-1</strong>", html=True)
        self.assertContains(response, "Session earnings")
        self.assertContains(response, "Session payment")
        entries = list(self.sender.wallet.transactions.all())
        self.assertEqual(list(response.context["page_obj"]), entries)
        html = response.content.decode()
        positions = [html.index(f'data-transaction="{entry.pk}"') for entry in entries]
        self.assertEqual(positions, sorted(positions))
        for entry in entries:
            self.assertContains(response, entry.created_at.strftime("%H:%M UTC"))
        self.assertEqual(before, [list(model.objects.order_by("pk").values()) for model in [Wallet, CreditTransaction]])
        self.assertNotContains(response, 'action="' + self.url + '"')

    def test_empty_history_and_zero_balance_are_honest(self):
        CreditTransaction.objects.filter(wallet=self.sender.wallet).delete()
        Wallet.objects.filter(user=self.sender).update(balance=0)
        response = self.client.get(self.url)
        self.assertContains(response, "Available balance: 0 credits")
        self.assertContains(response, "Your balance is zero.")
        self.assertContains(response, "0 transactions")
        self.assertContains(response, "No transactions yet.")
        self.assertNotContains(response, 'data-transaction=')
        self.assertNotContains(response, 'aria-label="Transaction history pages"')

    def test_signed_entries_do_not_expose_other_accounts_or_follow_forged_ids(self):
        CreditTransaction.objects.filter(wallet=self.stranger.wallet).update(description="PRIVATE-OTHER-ACCOUNT-LEDGER")
        response = self.client.get(self.url, {"wallet": self.stranger.wallet.pk, "user": self.stranger.pk})
        self.assertEqual(response.context["wallet"].user_id, self.sender.pk)
        self.assertTrue(all(entry.wallet.user_id == self.sender.pk for entry in response.context["page_obj"]))
        self.assertNotContains(response, "PRIVATE-OTHER-ACCOUNT-LEDGER")
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_existing_links_readable_rules_and_scoped_assets(self):
        response = self.client.get(self.url)
        for destination in [reverse("accounts:dashboard"), reverse("barters:my_requests"), "#transaction-history"]:
            self.assertContains(response, f'href="{destination}"')
        for text in ["Your time-credit transaction history", "Each participant confirms completion there after its scheduled end time.",
                     "Every account receives 5 welcome credits once.", "the learner has enough credits", "paid by the learner"]:
            self.assertContains(response, text)
        self.assertContains(response, 'tabindex="0" role="region"')
        self.assertContains(response, 'aria-label="Transactions, newest first"')
        self.assertContains(response, "/static/css/wallet.css")
        self.assertNotContains(self.client.get(reverse("barters:my_requests")), "/static/css/wallet.css")

    def test_history_escapes_descriptions_and_wraps_long_content_without_new_actions(self):
        text = '<script>alert("private")</script> ' + "Long description " * 20
        CreditTransaction.objects.filter(wallet=self.sender.wallet).update(description=text)
        response = self.client.get(self.url)
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, '<script>alert("private")</script>')
        self.assertContains(response, "Long description")
        self.assertNotContains(response, 'data-transaction-action')

    def test_pagination_preserves_newest_first_and_invalid_page_fallback(self):
        entries = [CreditTransaction(wallet=self.sender.wallet, kind="earned", amount=1, description=f"Fixture session earnings {i}") for i in range(26)]
        CreditTransaction.objects.bulk_create(entries)
        Wallet.objects.filter(user=self.sender).update(balance=31)
        CreditTransaction.objects.filter(wallet=self.sender.wallet).update(created_at=timezone.now())
        newest = list(self.sender.wallet.transactions.all())
        first = self.client.get(self.url)
        self.assertEqual(list(first.context["page_obj"]), newest[:25])
        self.assertContains(first, 'href="?page=2#transaction-history"')
        second = self.client.get(self.url, {"page": 2})
        self.assertEqual(list(second.context["page_obj"]), newest[25:])
        self.assertContains(second, "Page 2 of 2")
        self.assertContains(second, 'href="?page=1#transaction-history"')
        for parameter, expected_page in [("invalid", 1), ("9999", 2)]:
            self.assertEqual(self.client.get(self.url, {"page": parameter}).context["page_obj"].number, expected_page)

    def test_login_required_and_post_cannot_change_balance(self):
        self.assertEqual(self.client.post(self.url, {"balance": 999}).status_code, 405)
        self.assertEqual(Wallet.objects.get(user=self.sender).balance, 5)
        self.client.logout()
        self.assertRedirects(self.client.get(self.url), reverse("accounts:login") + "?next=" + self.url)
