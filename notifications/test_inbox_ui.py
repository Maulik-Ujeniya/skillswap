from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from barters.models import BarterRequest, BarterSession
from barters.services import send_barter_message
from credits.models import CreditTransaction, Wallet
from .models import Notification
from .tests import NotificationFixtures


class InboxPresentationTests(NotificationFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("notifications:inbox")
        self.client.force_login(self.sender)

    def test_empty_inbox_and_all_read_states_are_distinct(self):
        empty = self.client.get(self.url)
        self.assertContains(empty, "No notifications yet.")
        self.assertContains(empty, "0 total updates")
        self.assertNotContains(empty, 'data-notification=')
        self.message_to_sender()
        item = Notification.objects.get()
        self.client.post(reverse("notifications:read", args=[item.pk]))
        read = self.client.get(self.url)
        self.assertContains(read, "You're all caught up. No unread notifications.")
        self.assertContains(read, "1 total update")
        self.assertContains(read, 'class="nf-update nf-read"')
        self.assertNotContains(read, "No notifications yet.")
        self.assertNotContains(read, 'action="' + reverse("notifications:read", args=[item.pk]) + '"')

    def test_global_unread_summary_and_total_do_not_use_page_length(self):
        for i in range(22):
            self.message_to_sender(content=f"Fixture conversation {i}")
        oldest = Notification.objects.order_by("pk").first()
        self.client.post(reverse("notifications:read", args=[oldest.pk]))
        ordered = list(Notification.objects.filter(recipient=self.sender))
        first = self.client.get(self.url)
        self.assertEqual(str(first.context["notification_unread_count"]), "21")
        self.assertContains(first, f'<p class="nf-unread-number">{Notification.objects.filter(recipient=self.sender, is_read=False).count()}<span>unread across your inbox</span></p>', html=True)
        self.assertContains(first, "22 total updates")
        self.assertEqual(list(first.context["page_obj"]), ordered[:20])
        self.assertContains(first, 'href="?page=2#notification-feed"')
        second = self.client.get(self.url, {"page": 2})
        self.assertEqual(list(second.context["page_obj"]), ordered[20:])
        self.assertEqual(str(second.context["notification_unread_count"]), "21")
        self.assertContains(second, "Page 2 of 2")
        self.assertContains(second, 'href="?page=1#notification-feed"')

    def test_order_dates_read_timestamps_and_message_escaping(self):
        self.message_to_sender()
        first = Notification.objects.get()
        self.message_to_sender()
        second = Notification.objects.order_by("-pk").first()
        yesterday = timezone.now() - timedelta(days=1)
        Notification.objects.filter(pk=first.pk).update(created_at=yesterday, message="<script>unsafe</script> " + "Long update " * 15)
        self.client.post(reverse("notifications:read", args=[first.pk]))
        response = self.client.get(self.url)
        self.assertContains(response, 'class="nf-update nf-unread"', count=1)
        self.assertContains(response, 'class="nf-update nf-read"', count=1)
        self.assertContains(response, 'class="nf-date"', count=2)
        self.assertContains(response, "&lt;script&gt;unsafe&lt;/script&gt;")
        self.assertNotContains(response, "<script>unsafe</script>")
        self.assertContains(response, yesterday.strftime("%H:%M UTC"))
        html = response.content.decode()
        self.assertLess(html.index(f'data-notification="{second.pk}"'), html.index(f'data-notification="{first.pk}"'))
        first.refresh_from_db()
        self.assertContains(response, first.read_at.strftime("%H:%M UTC"))

    def test_safe_open_and_csrf_post_only_read_remain_separate(self):
        self.message_to_sender()
        item = Notification.objects.get()
        open_url = reverse("notifications:open", args=[item.pk])
        read_url = reverse("notifications:read", args=[item.pk])
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.sender)
        page = secure.get(self.url)
        self.assertContains(page, f'href="{open_url}"')
        self.assertContains(page, f'method="post" action="{read_url}"')
        self.assertContains(page, 'name="csrfmiddlewaretoken"')
        self.assertRedirects(secure.get(open_url), item.destination)
        item.refresh_from_db()
        self.assertFalse(item.is_read)
        self.assertEqual(secure.get(read_url).status_code, 405)
        self.assertEqual(secure.post(read_url).status_code, 403)
        self.assertRedirects(secure.post(read_url, {"csrfmiddlewaretoken": secure.cookies["csrftoken"].value}), self.url)
        item.refresh_from_db()
        self.assertTrue(item.is_read)
        self.assertEqual(Notification.objects.count(), 1)

    def test_unavailable_destination_has_no_link_and_private_data_stays_private(self):
        self.message_to_sender(content="PRIVATE CHAT BODY SHOULD NEVER APPEAR")
        item = Notification.objects.get()
        Notification.objects.filter(pk=item.pk).update(destination="https://unsafe.example/")
        send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Other direction")
        Notification.objects.exclude(recipient=self.sender).update(message="OTHER RECIPIENT PRIVATE UPDATE")
        response = self.client.get(self.url, {"recipient": self.recipient.pk})
        self.assertContains(response, "This record is no longer available.")
        self.assertNotContains(response, f'href="{reverse("notifications:open", args=[item.pk])}"')
        self.assertNotContains(response, 'href="https://unsafe.example/"')
        self.assertNotContains(response, "PRIVATE CHAT BODY SHOULD NEVER APPEAR")
        self.assertNotContains(response, "OTHER RECIPIENT PRIVATE UPDATE")

    def test_get_navigation_and_scoped_styles_do_not_mutate_workflows(self):
        self.message_to_sender()
        models = [Notification, BarterRequest, BarterSession, Wallet, CreditTransaction]
        before = [list(model.objects.order_by("pk").values()) for model in models]
        response = self.client.get(self.url)
        self.assertIn("no-store", response.headers["Cache-Control"])
        for destination in [reverse("accounts:dashboard"), reverse("barters:my_requests"), "#notification-feed"]:
            self.assertContains(response, f'href="{destination}"')
        self.assertContains(response, "Opening an update leaves it unread until you choose Mark as read.")
        self.assertContains(response, "/static/css/notifications.css")
        self.assertNotContains(self.client.get(reverse("barters:my_requests")), "/static/css/notifications.css")
        self.assertEqual(before, [list(model.objects.order_by("pk").values()) for model in models])

    def test_guest_and_nonrecipient_cannot_read_or_act(self):
        self.message_to_sender()
        item = Notification.objects.get()
        self.client.force_login(self.stranger)
        self.assertNotContains(self.client.get(self.url), item.message)
        self.assertEqual(self.client.get(reverse("notifications:open", args=[item.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("notifications:read", args=[item.pk])).status_code, 404)
        self.client.logout()
        self.assertRedirects(self.client.get(self.url), reverse("accounts:login") + "?next=" + self.url)
