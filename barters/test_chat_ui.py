from datetime import datetime, timezone

from django.test import TestCase
from django.urls import reverse

from .models import BarterMessage
from .services import send_barter_message
from .test_chat import AcceptedBarterFixtures


class ChatPresentationTests(AcceptedBarterFixtures, TestCase):
    def setUp(self):
        self.url = reverse("barters:chat", args=[self.accepted.pk])
        self.client.force_login(self.sender)

    def test_counterpart_identity_and_existing_workflow_links_for_both_users(self):
        for actor, other in [(self.sender, self.recipient), (self.recipient, self.sender)]:
            with self.subTest(actor=actor.username):
                self.client.force_login(actor)
                response = self.client.get(self.url)
                self.assertContains(response, f'<h1 id="conversation-title">{other.username}</h1>', html=True)
                self.assertContains(response, "Accepted barter")
                for destination in [self.url, reverse("barters:my_requests"),
                                    reverse("barters:sessions", args=[self.accepted.pk]),
                                    reverse("credits:wallet") + "#transaction-history",
                                    self.requested.get_absolute_url()]:
                    self.assertContains(response, f'href="{destination}"')
                self.assertIn("no-store", response.headers["Cache-Control"])

    def test_bubbles_dates_order_and_safe_multiline_text(self):
        first = send_barter_message(request_id=self.accepted.pk, sender=self.sender,
                                   content='First line\n<script>alert("unsafe")</script>')
        second = send_barter_message(request_id=self.accepted.pk, sender=self.recipient,
                                    content="A reply with https://example.com/" + "x" * 300)
        BarterMessage.objects.filter(pk=first.pk).update(created_at=datetime(2026, 1, 1, 12, tzinfo=timezone.utc))
        BarterMessage.objects.filter(pk=second.pk).update(created_at=datetime(2026, 1, 2, 13, tzinfo=timezone.utc))
        for actor in [self.sender, self.recipient]:
            self.client.force_login(actor)
            response = self.client.get(self.url)
            self.assertContains(response, 'class="bc-message bc-sent"', count=1)
            self.assertContains(response, 'class="bc-message bc-received"', count=1)
            self.assertContains(response, 'class="bc-day"', count=2)
            self.assertContains(response, "Thursday, 1 January 2026")
            self.assertContains(response, "Friday, 2 January 2026")
            self.assertContains(response, "First line<br>&lt;script&gt;")
            self.assertNotContains(response, '<script>alert("unsafe")</script>')
            self.assertEqual(list(response.context["chat_messages"]), [first, second])
            html = response.content.decode()
            self.assertLess(html.index("First line<br>"), html.index("A reply with"))
            self.assertContains(response, 'datetime="2026-01-02T13:00:00+00:00"')

    def test_invalid_message_retains_draft_errors_and_valid_post_contract(self):
        draft = '<img src=x onerror=alert(1)>' + "x" * 2001
        response = self.client.post(self.url, {"content": draft})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"]["content"].value(), draft)
        self.assertContains(response, 'role="alert"')
        self.assertContains(response, 'aria-invalid="true"')
        self.assertContains(response, "&lt;img src=x onerror=alert(1)&gt;")
        self.assertNotContains(response, '<img src=x onerror=alert(1)>')
        self.assertContains(response, f'method="post" action="{self.url}"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, 'maxlength="2000"')
        self.assertFalse(BarterMessage.objects.exists())

    def test_empty_state_and_scoped_enhancements_do_not_leak_to_other_pages(self):
        response = self.client.get(self.url)
        self.assertContains(response, "No messages yet.")
        self.assertContains(response, 'data-chat-count hidden')
        self.assertContains(response, 'data-chat-keyboard hidden')
        self.assertContains(response, 'data-chat-thread tabindex="0"')
        self.assertContains(response, 'type="submit"')
        self.assertNotContains(response, 'bc-message bc-sent')
        self.assertContains(response, "/static/css/barter-chat.css")
        self.assertContains(response, "/static/js/barter-chat.js")
        other = self.client.get(reverse("barters:my_requests"))
        self.assertNotContains(other, "/static/css/barter-chat.css")
        self.assertNotContains(other, "/static/js/barter-chat.js")

    def test_hidden_skill_link_retains_existing_owner_visibility(self):
        self.requested.is_hidden = True
        self.requested.save(update_fields=["is_hidden"])
        destination = f'href="{self.requested.get_absolute_url()}"'
        self.assertNotContains(self.client.get(self.url), destination)
        self.client.force_login(self.recipient)
        self.assertContains(self.client.get(self.url), destination)

    def test_send_feedback_refresh_and_recipient_notification_remain_intact(self):
        from notifications.models import Notification

        before = Notification.objects.count()
        response = self.client.post(self.url, {"content": "One message from the composer"}, follow=True)
        self.assertRedirects(response, self.url)
        self.assertContains(response, "Message sent.")
        self.assertContains(response, 'role="status"')
        message = BarterMessage.objects.get()
        notification = Notification.objects.get(event_key=f"chat_message:{message.pk}")
        self.assertEqual(notification.recipient, self.recipient)
        self.assertEqual(notification.destination, self.url)
        for _ in range(2):
            self.client.get(self.url)
        self.assertEqual(BarterMessage.objects.count(), 1)
        self.assertEqual(Notification.objects.count(), before + 1)
