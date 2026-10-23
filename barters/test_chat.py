from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from .models import BarterMessage, BarterRequest
from .services import send_barter_message, transition_barter_request
from .tests import BarterFixtures, make_skill


User = get_user_model()


class AcceptedBarterFixtures(BarterFixtures):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.accepted = BarterRequest.objects.create(
            sender=cls.sender, recipient=cls.recipient, requested_skill=cls.requested,
            message="Let us exchange skills.",
        )
        transition_barter_request(request_id=cls.accepted.pk, actor=cls.recipient, status="accepted")
        cls.accepted.refresh_from_db()


class BarterMessageModelTests(AcceptedBarterFixtures, TestCase):
    def test_valid_message_relationships_and_timestamp(self):
        message = BarterMessage(barter_request=self.accepted, sender=self.sender, content="Hello, ready to learn!")
        message.full_clean()
        message.save()
        self.assertEqual(self.accepted.chat_messages.get(), message)
        self.assertEqual(self.sender.barter_messages.get(), message)
        self.assertIsNotNone(message.created_at)

    def test_model_rejects_empty_whitespace_and_overlong_content(self):
        for content in ["", " \n\t ", "x" * 2001]:
            with self.subTest(length=len(content)):
                message = BarterMessage(barter_request=self.accepted, sender=self.sender, content=content)
                with self.assertRaises(ValidationError) as caught:
                    message.full_clean()
                self.assertIn("content", caught.exception.message_dict)

    def test_model_rejects_nonparticipant_sender(self):
        message = BarterMessage(barter_request=self.accepted, sender=self.stranger, content="Not allowed")
        with self.assertRaises(ValidationError) as caught:
            message.full_clean()
        self.assertIn("sender", caught.exception.message_dict)

    def test_model_rejects_nonaccepted_request(self):
        pending = self.make_request()
        message = BarterMessage(barter_request=pending, sender=self.sender, content="Too early")
        with self.assertRaises(ValidationError) as caught:
            message.full_clean()
        self.assertIn("barter_request", caught.exception.message_dict)

    def test_service_rechecks_permissions_and_message_validation(self):
        with self.assertRaises(PermissionDenied):
            send_barter_message(request_id=self.accepted.pk, sender=self.stranger, content="Unauthorized")
        pending = self.make_request()
        with self.assertRaises(PermissionDenied):
            send_barter_message(request_id=pending.pk, sender=self.sender, content="Not accepted")
        for content in [" \n ", "x" * 2001]:
            with self.assertRaises(ValidationError):
                send_barter_message(request_id=self.accepted.pk, sender=self.sender, content=content)
        self.assertFalse(BarterMessage.objects.exists())


class BarterChatViewTests(AcceptedBarterFixtures, TestCase):
    def setUp(self):
        self.url = reverse("barters:chat", args=[self.accepted.pk])
        self.client.force_login(self.sender)

    def test_both_participants_can_view_chat(self):
        for actor in [self.sender, self.recipient]:
            with self.subTest(actor=actor.username):
                self.client.force_login(actor)
                response = self.client.get(self.url)
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "barters/chat.html")
                self.assertContains(response, "No messages yet.")
                self.assertContains(response, "Refresh conversation")
                self.assertIn("no-store", response.headers["Cache-Control"])

    def test_both_participants_can_send_and_see_each_others_messages(self):
        for actor, content in [(self.sender, "Hello from the requester"), (self.recipient, "Hello from the recipient")]:
            self.client.force_login(actor)
            response = self.client.post(self.url, {"content": content}, follow=True)
            self.assertRedirects(response, self.url)
            self.assertContains(response, "Message sent.")
        self.assertEqual(list(BarterMessage.objects.values_list("sender_id", "content")), [
            (self.sender.pk, "Hello from the requester"), (self.recipient.pk, "Hello from the recipient"),
        ])
        self.assertContains(response, "Hello from the requester")
        self.assertContains(response, "Hello from the recipient")
        self.assertContains(response, "<time ")
        self.assertContains(response, self.sender.username)
        self.assertContains(response, self.recipient.username)

    def test_guests_cannot_read_or_send(self):
        guest = Client()
        self.assertRedirects(guest.get(self.url), reverse("accounts:login") + "?next=" + self.url)
        self.assertEqual(guest.post(self.url, {"content": "Guest message"}).status_code, 302)
        self.assertFalse(BarterMessage.objects.exists())

    def test_outsiders_cannot_read_or_send_even_with_forged_ids(self):
        send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Private conversation content")
        self.client.force_login(self.stranger)
        response = self.client.get(self.url, {"sender": self.sender.pk})
        self.assertEqual(response.status_code, 404)
        self.assertNotContains(response, "Private conversation content", status_code=404)
        self.assertEqual(self.client.post(self.url, {"sender": self.sender.pk, "content": "Forged identity"}).status_code, 404)
        self.assertEqual(BarterMessage.objects.count(), 1)

    def test_staff_or_superuser_status_does_not_bypass_participation(self):
        self.stranger.is_staff = self.stranger.is_superuser = True
        self.stranger.save()
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"content": "Admin attempt"}).status_code, 404)

    def test_pending_rejected_and_cancelled_chats_are_unavailable(self):
        for status in ["pending", "rejected", "cancelled"]:
            skill = make_skill(self.recipient, status + " chat skill")
            barter = BarterRequest.objects.create(sender=self.sender, recipient=self.recipient, requested_skill=skill, message="Chat status test")
            if status != "pending":
                transition_barter_request(request_id=barter.pk, actor=self.sender if status == "cancelled" else self.recipient, status=status)
            for actor in [self.sender, self.recipient]:
                with self.subTest(status=status, actor=actor.username):
                    self.client.force_login(actor)
                    url = reverse("barters:chat", args=[barter.pk])
                    self.assertEqual(self.client.get(url).status_code, 403)
                    self.assertEqual(self.client.post(url, {"content": "Blocked"}).status_code, 403)
        self.assertFalse(BarterMessage.objects.exists())

    def test_nonempty_message_validation(self):
        for content in ["", " \n\t "]:
            with self.subTest(content=repr(content)):
                response = self.client.post(self.url, {"content": content})
                self.assertEqual(response.status_code, 200)
                self.assertIn("content", response.context["form"].errors)
        self.assertFalse(BarterMessage.objects.exists())

    def test_character_limit_accepts_2000_and_rejects_2001(self):
        self.assertRedirects(self.client.post(self.url, {"content": "x" * 2000}), self.url)
        response = self.client.post(self.url, {"content": "x" * 2001})
        self.assertIn("content", response.context["form"].errors)
        self.assertEqual(BarterMessage.objects.count(), 1)
        self.assertEqual(len(BarterMessage.objects.get().content), 2000)

    def test_sender_and_request_come_from_session_and_route(self):
        unrelated = BarterRequest.objects.create(sender=self.stranger, recipient=self.recipient, requested_skill=self.requested, message="Another request")
        response = self.client.post(self.url, {
            "content": "  A valid message  ", "sender": self.stranger.pk,
            "sender_id": self.stranger.pk, "barter_request": unrelated.pk,
            "barter_request_id": unrelated.pk, "created_at": "2000-01-01",
        })
        self.assertRedirects(response, self.url)
        message = BarterMessage.objects.get()
        self.assertEqual(message.sender, self.sender)
        self.assertEqual(message.barter_request, self.accepted)
        self.assertEqual(message.content, "A valid message")
        self.assertNotEqual(message.created_at.year, 2000)

    def test_conversations_are_isolated(self):
        other_skill = make_skill(self.recipient, "Another chat skill")
        other_request = BarterRequest.objects.create(sender=self.sender, recipient=self.recipient, requested_skill=other_skill, message="Another conversation")
        transition_barter_request(request_id=other_request.pk, actor=self.recipient, status="accepted")
        first = send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="First conversation only")
        send_barter_message(request_id=other_request.pk, sender=self.sender, content="Second conversation only")
        response = self.client.get(self.url, {"barter_request": other_request.pk})
        self.assertEqual(list(response.context["chat_messages"]), [first])
        self.assertNotContains(response, "Second conversation only")

    def test_messages_are_oldest_first_with_stable_timestamp_ties(self):
        first = send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="First message")
        second = send_barter_message(request_id=self.accepted.pk, sender=self.recipient, content="Second message")
        now = timezone.now()
        BarterMessage.objects.filter(pk=first.pk).update(created_at=now)
        BarterMessage.objects.filter(pk=second.pk).update(created_at=now - timedelta(hours=1))
        response = self.client.get(self.url)
        self.assertEqual(list(response.context["chat_messages"]), [second, first])
        BarterMessage.objects.all().update(created_at=now)
        response = self.client.get(self.url)
        self.assertEqual(list(response.context["chat_messages"]), [first, second])

    def test_csrf_is_required_and_valid_token_works(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.sender)
        self.assertEqual(client.post(self.url, {"content": "Blocked"}).status_code, 403)
        response = client.get(self.url)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        response = client.post(self.url, {"content": "CSRF verified", "csrfmiddlewaretoken": client.cookies["csrftoken"].value})
        self.assertRedirects(response, self.url)
        self.assertEqual(BarterMessage.objects.get().content, "CSRF verified")

    def test_success_redirect_and_refresh_do_not_send_twice(self):
        response = self.client.post(self.url, {"content": "Send once"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url)
        self.client.get(response.url)
        self.client.get(response.url)
        self.assertEqual(BarterMessage.objects.count(), 1)

    def test_message_html_is_escaped(self):
        self.client.post(self.url, {"content": "<script>alert('chat')</script>"})
        response = self.client.get(self.url)
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, "<script>alert(")

    def test_chat_links_are_available_only_for_accepted_requests(self):
        pending = self.make_request()
        accepted_link = 'href="' + self.url + '"'
        pending_link = 'href="' + reverse("barters:chat", args=[pending.pk]) + '"'
        for actor in [self.sender, self.recipient]:
            self.client.force_login(actor)
            response = self.client.get(reverse("barters:my_requests"))
            self.assertContains(response, accepted_link)
            self.assertNotContains(response, pending_link)
        transition_barter_request(request_id=pending.pk, actor=self.recipient, status="rejected")
        self.assertNotContains(self.client.get(reverse("barters:my_requests")), pending_link)

    def test_missing_request_and_unsupported_methods(self):
        url = reverse("barters:chat", args=[999999])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, {"content": "No request"}).status_code, 404)
        self.assertEqual(self.client.put(self.url, "content=not-supported").status_code, 405)
        self.assertFalse(BarterMessage.objects.exists())

    def test_sending_preserves_request_state_and_original_message(self):
        before = BarterRequest.objects.get(pk=self.accepted.pk)
        self.client.post(self.url, {"content": "Only add a chat message"})
        after = BarterRequest.objects.get(pk=self.accepted.pk)
        for field in ["status", "message", "sender_id", "recipient_id", "requested_skill_id", "created_at", "updated_at"]:
            self.assertEqual(getattr(before, field), getattr(after, field))

    def test_thread_and_message_senders_do_not_cause_per_message_queries(self):
        for index in range(5):
            send_barter_message(request_id=self.accepted.pk, sender=self.sender if index % 2 else self.recipient, content=f"Message {index}")
        # Session/auth (2), barter (1), messages with senders (1), navbar unread count (1).
        with self.assertNumQueries(5):
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, 200)


class ConcurrentChatTests(TransactionTestCase):
    def test_both_participants_can_send_without_losing_messages(self):
        sender = User.objects.create_user(username="chat_sender")
        recipient = User.objects.create_user(username="chat_recipient")
        skill = make_skill(recipient)
        barter = BarterRequest.objects.create(sender=sender, recipient=recipient, requested_skill=skill, message="Chat concurrency")
        transition_barter_request(request_id=barter.pk, actor=recipient, status="accepted")
        barrier = Barrier(2)

        def send(user_id):
            close_old_connections()
            try:
                actor = User.objects.get(pk=user_id)
                barrier.wait(timeout=10)
                return send_barter_message(request_id=barter.pk, sender=actor, content=f"Hello from {actor.username}").pk
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            message_ids = list(executor.map(send, [sender.pk, recipient.pk]))
        self.assertEqual(len(set(message_ids)), 2)
        self.assertEqual(set(BarterMessage.objects.values_list("sender_id", flat=True)), {sender.pk, recipient.pk})
