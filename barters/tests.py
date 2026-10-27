from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from skills.models import SkillListing

from .models import BarterRequest
from .services import create_barter_request, transition_barter_request


User = get_user_model()


def make_skill(owner, title="Python lessons"):
    return SkillListing.objects.create(
        owner=owner, title=title, category="technology",
        description="Learn useful skills through practical lessons.",
        proficiency_level="advanced", availability_status="available",
    )


class BarterFixtures:
    @classmethod
    def setUpTestData(cls):
        cls.sender = User.objects.create_user(username="sender", email="sender@example.com")
        cls.recipient = User.objects.create_user(username="recipient", email="recipient@example.com")
        cls.stranger = User.objects.create_user(username="stranger")
        cls.requested = make_skill(cls.recipient)
        cls.offered = make_skill(cls.sender, "Design mentoring")
        cls.unowned = make_skill(cls.stranger, "Music lessons")

    def make_request(self, **overrides):
        return BarterRequest.objects.create(**{
            "sender": self.sender, "recipient": self.recipient,
            "requested_skill": self.requested, "offered_skill": self.offered,
            "message": "I would love to learn this skill.", **overrides,
        })


class BarterModelTests(BarterFixtures, TestCase):
    def test_relationships_status_and_timestamps(self):
        barter = self.make_request()
        self.assertEqual(barter.status, BarterRequest.Status.PENDING)
        self.assertEqual(self.sender.sent_barter_requests.get(), barter)
        self.assertEqual(self.recipient.received_barter_requests.get(), barter)
        self.assertEqual(self.requested.barter_requests.get(), barter)
        self.assertIsNotNone(barter.created_at)
        self.assertIsNotNone(barter.updated_at)
        barter.full_clean()

    def test_offered_skill_is_optional(self):
        barter = self.make_request(offered_skill=None)
        barter.full_clean()
        self.assertIsNone(barter.offered_skill)

    def test_validation_rejects_self_requests_and_wrong_skill_owners(self):
        cases = [
            ({"recipient": self.sender}, "recipient"),
            ({"recipient": self.stranger}, "requested_skill"),
            ({"offered_skill": self.unowned}, "offered_skill"),
            ({"requested_skill_id": 999999}, "requested_skill"),
        ]
        for overrides, field in cases:
            with self.subTest(field=field, overrides=tuple(overrides)):
                data = {"sender": self.sender, "recipient": self.recipient, "requested_skill": self.requested, "message": "Hello!"}
                if "requested_skill_id" in overrides:
                    data.pop("requested_skill")
                barter = BarterRequest(**{**data, **overrides})
                with self.assertRaises(ValidationError) as caught:
                    barter.full_clean()
                self.assertIn(field, caught.exception.message_dict)

    def test_blank_and_overlong_messages_are_rejected(self):
        for message in ["", " " * 10, "x" * 501]:
            with self.subTest(length=len(message)):
                barter = BarterRequest(sender=self.sender, recipient=self.recipient, requested_skill=self.requested, message=message)
                with self.assertRaises(ValidationError) as caught:
                    barter.full_clean()
                self.assertIn("message", caught.exception.message_dict)

    def test_database_prevents_duplicate_pending_requests(self):
        self.make_request()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_request(offered_skill=None)

    def test_database_rejects_self_requests_and_invalid_statuses(self):
        for overrides in [{"sender": self.recipient}, {"status": "invented"}]:
            with self.subTest(overrides=overrides):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    self.make_request(**overrides)

    def test_model_validation_requires_pending_initial_status(self):
        barter = BarterRequest(sender=self.sender, recipient=self.recipient, requested_skill=self.requested, message="Hello", status="accepted")
        with self.assertRaises(ValidationError) as caught:
            barter.full_clean()
        self.assertIn("status", caught.exception.message_dict)

    def test_completed_status_cannot_be_reopened_in_model_validation(self):
        barter = self.make_request()
        transition_barter_request(request_id=barter.pk, actor=self.recipient, status="accepted")
        barter.refresh_from_db()
        barter.status = "pending"
        with self.assertRaises(ValidationError) as caught:
            barter.full_clean()
        self.assertIn("status", caught.exception.message_dict)

    def test_deleting_offered_skill_is_blocked_and_preserves_request_and_users(self):
        barter = self.make_request()
        with self.assertRaises(ProtectedError):
            self.offered.delete()
        barter.refresh_from_db()
        self.assertEqual(barter.offered_skill_id, self.offered.pk)
        self.assertEqual(User.objects.count(), 3)
        self.assertTrue(User.objects.get(pk=self.sender.pk).profile)


class BarterCreationTests(BarterFixtures, TestCase):
    def setUp(self):
        self.client.force_login(self.sender)
        self.url = reverse("barters:create", args=[self.requested.pk])

    def test_form_lists_only_sender_owned_offers(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["form"].fields["offered_skill"].queryset), [self.offered])
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertEqual(set(response.context["form"].fields), {"offered_skill", "message"})

    def test_creation_with_offer_derives_participants_skill_and_status(self):
        response = self.client.post(self.url, {
            "offered_skill": self.offered.pk, "message": "  Let's learn together!  ",
            "sender": self.stranger.pk, "recipient": self.stranger.pk,
            "requested_skill": self.unowned.pk, "status": "accepted",
        }, follow=True)
        self.assertRedirects(response, reverse("barters:my_requests"))
        self.assertContains(response, "Your barter request has been sent.")
        barter = BarterRequest.objects.get()
        self.assertEqual((barter.sender, barter.recipient), (self.sender, self.recipient))
        self.assertEqual(barter.requested_skill, self.requested)
        self.assertEqual(barter.offered_skill, self.offered)
        self.assertEqual(barter.message, "Let's learn together!")
        self.assertEqual(barter.status, "pending")

    def test_creation_without_offer(self):
        self.assertRedirects(self.client.post(self.url, {"message": "Could you teach me?"}), reverse("barters:my_requests"))
        self.assertIsNone(BarterRequest.objects.get().offered_skill)

    def test_self_requests_forbidden_on_get_and_post(self):
        url = reverse("barters:create", args=[self.offered.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {"message": "Self request"}).status_code, 403)
        self.assertFalse(BarterRequest.objects.exists())

    def test_forged_or_nonexistent_offer_is_rejected(self):
        for offered_id in [self.requested.pk, self.unowned.pk, 999999]:
            with self.subTest(offered_id=offered_id):
                response = self.client.post(self.url, {"offered_skill": offered_id, "message": "Invalid offer"})
                self.assertEqual(response.status_code, 200)
                self.assertIn("offered_skill", response.context["form"].errors)
        self.assertFalse(BarterRequest.objects.exists())

    def test_invalid_message_does_not_create_request(self):
        for message in ["", "  ", "x" * 501]:
            with self.subTest(length=len(message)):
                response = self.client.post(self.url, {"message": message})
                self.assertIn("message", response.context["form"].errors)
        self.assertFalse(BarterRequest.objects.exists())

    def test_duplicate_pending_request_shows_validation_error(self):
        self.make_request()
        response = self.client.post(self.url, {"message": "A duplicate request"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "You already have a pending request for this skill.")
        self.assertEqual(BarterRequest.objects.count(), 1)

    def test_different_senders_and_requested_skills_are_allowed(self):
        self.make_request()
        create_barter_request(sender=self.stranger, requested_skill=self.requested, message="Another sender")
        another = make_skill(self.recipient, "Another requested skill")
        create_barter_request(sender=self.sender, requested_skill=another, message="Another skill")
        self.assertEqual(BarterRequest.objects.count(), 3)

    def test_new_request_allowed_after_each_terminal_status(self):
        for status in ["accepted", "rejected", "cancelled"]:
            with self.subTest(status=status):
                skill = make_skill(self.recipient, status + " skill")
                barter = create_barter_request(sender=self.sender, requested_skill=skill, message="First request")
                actor = self.sender if status == "cancelled" else self.recipient
                transition_barter_request(request_id=barter.pk, actor=actor, status=status)
                new = create_barter_request(sender=self.sender, requested_skill=skill, message="A new request")
                self.assertEqual(new.status, "pending")
                self.assertNotEqual(new.pk, barter.pk)

    def test_service_rejects_wrong_offer_ownership_and_self_request(self):
        for requested, offered in [(self.requested, self.unowned), (self.offered, None)]:
            with self.subTest(requested=requested.pk):
                with self.assertRaises(ValidationError):
                    create_barter_request(sender=self.sender, requested_skill=requested, offered_skill=offered, message="Invalid relationship")
        self.assertFalse(BarterRequest.objects.exists())

    def test_guest_redirect_and_nonexistent_skill(self):
        guest = Client()
        self.assertRedirects(guest.get(self.url), reverse("accounts:login") + "?next=" + self.url)
        self.assertEqual(guest.post(self.url, {"message": "Guest"}).status_code, 302)
        self.assertEqual(self.client.get(reverse("barters:create", args=[999999])).status_code, 404)

    def test_creation_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.sender)
        self.assertEqual(client.post(self.url, {"message": "Blocked"}).status_code, 403)
        client.get(self.url)
        response = client.post(self.url, {"message": "With CSRF", "csrfmiddlewaretoken": client.cookies["csrftoken"].value})
        self.assertRedirects(response, reverse("barters:my_requests"))
        self.assertEqual(BarterRequest.objects.count(), 1)


class BarterWorkflowTests(BarterFixtures, TestCase):
    def setUp(self):
        self.barter = self.make_request()

    def test_recipient_can_accept_and_reject_and_sender_can_cancel(self):
        for action, status in [("accept", "accepted"), ("reject", "rejected"), ("cancel", "cancelled")]:
            with self.subTest(action=action):
                skill = make_skill(self.recipient, action + " workflow")
                barter = create_barter_request(sender=self.sender, requested_skill=skill, message="Workflow request")
                previous_update = barter.updated_at
                self.client.force_login(self.sender if action == "cancel" else self.recipient)
                response = self.client.post(reverse("barters:" + action, args=[barter.pk]), {"status": "invented"})
                self.assertRedirects(response, reverse("barters:my_requests"))
                barter.refresh_from_db()
                self.assertEqual(barter.status, status)
                self.assertGreaterEqual(barter.updated_at, previous_update)

    def test_wrong_roles_and_unrelated_users_cannot_act(self):
        for actor, actions in [(self.sender, ["accept", "reject"]), (self.recipient, ["cancel"]), (self.stranger, ["accept", "reject", "cancel"])]:
            self.client.force_login(actor)
            for action in actions:
                with self.subTest(actor=actor.username, action=action):
                    response = self.client.post(reverse("barters:" + action, args=[self.barter.pk]))
                    self.assertEqual(response.status_code, 403)
        self.barter.refresh_from_db()
        self.assertEqual(self.barter.status, "pending")

    def test_terminal_requests_cannot_be_acted_on_again(self):
        for terminal in ["accepted", "rejected", "cancelled"]:
            skill = make_skill(self.recipient, terminal + " final")
            barter = create_barter_request(sender=self.sender, requested_skill=skill, message="Final state request")
            transition_barter_request(request_id=barter.pk, actor=self.sender if terminal == "cancelled" else self.recipient, status=terminal)
            barter.refresh_from_db()
            updated = barter.updated_at
            for action in ["accept", "reject", "cancel"]:
                with self.subTest(terminal=terminal, action=action):
                    self.client.force_login(self.sender if action == "cancel" else self.recipient)
                    response = self.client.post(reverse("barters:" + action, args=[barter.pk]))
                    self.assertEqual(response.status_code, 409)
                    barter.refresh_from_db()
                    self.assertEqual(barter.status, terminal)
                    self.assertEqual(barter.updated_at, updated)

    def test_status_actions_require_post(self):
        for action in ["accept", "reject", "cancel"]:
            self.client.force_login(self.sender if action == "cancel" else self.recipient)
            url = reverse("barters:" + action, args=[self.barter.pk])
            self.assertEqual(self.client.get(url).status_code, 405)
        self.barter.refresh_from_db()
        self.assertEqual(self.barter.status, "pending")

    def test_actions_require_csrf_and_valid_tokens_work(self):
        for action, status in [("accept", "accepted"), ("reject", "rejected"), ("cancel", "cancelled")]:
            with self.subTest(action=action):
                skill = make_skill(self.recipient, action + " CSRF")
                barter = create_barter_request(sender=self.sender, requested_skill=skill, message="CSRF workflow")
                client = Client(enforce_csrf_checks=True)
                client.force_login(self.sender if action == "cancel" else self.recipient)
                url = reverse("barters:" + action, args=[barter.pk])
                self.assertEqual(client.post(url).status_code, 403)
                client.get(reverse("barters:my_requests"))
                self.assertRedirects(client.post(url, {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}), reverse("barters:my_requests"))
                barter.refresh_from_db()
                self.assertEqual(barter.status, status)

    def test_guest_actions_and_missing_request(self):
        for action in ["accept", "reject", "cancel"]:
            url = reverse("barters:" + action, args=[self.barter.pk])
            self.assertEqual(self.client.post(url).status_code, 302)
        self.client.force_login(self.recipient)
        self.assertEqual(self.client.post(reverse("barters:accept", args=[999999])).status_code, 404)

    def test_service_rejects_invalid_action_and_actor(self):
        with self.assertRaises(ValidationError):
            transition_barter_request(request_id=self.barter.pk, actor=self.recipient, status="pending")
        with self.assertRaises(PermissionDenied):
            transition_barter_request(request_id=self.barter.pk, actor=self.stranger, status="accepted")


class BarterPageTests(BarterFixtures, TestCase):
    def test_private_incoming_and_outgoing_lists(self):
        outgoing = self.make_request()
        incoming = create_barter_request(sender=self.stranger, requested_skill=self.offered, message="Incoming message")
        unrelated = create_barter_request(sender=self.stranger, requested_skill=self.requested, message="Unrelated private message")
        self.client.force_login(self.sender)
        response = self.client.get(reverse("barters:my_requests"))
        self.assertEqual(list(response.context["incoming_requests"]), [incoming])
        self.assertEqual(list(response.context["outgoing_requests"]), [outgoing])
        self.assertNotContains(response, unrelated.message)
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_guest_cannot_view_requests_and_empty_state_is_helpful(self):
        url = reverse("barters:my_requests")
        self.assertRedirects(self.client.get(url), reverse("accounts:login") + "?next=" + url)
        self.client.force_login(self.sender)
        response = self.client.get(url)
        self.assertContains(response, "No incoming requests yet.")
        self.assertContains(response, "No outgoing requests yet.")

    def test_controls_match_participant_and_pending_status(self):
        barter = self.make_request()
        for actor in [self.sender, self.recipient]:
            self.client.force_login(actor)
            response = self.client.get(reverse("barters:my_requests"))
            for action in ["accept", "reject", "cancel"]:
                action_html = 'action="' + reverse("barters:" + action, args=[barter.pk]) + '"'
                allowed = action == "cancel" if actor == self.sender else action in {"accept", "reject"}
                if allowed:
                    self.assertContains(response, action_html)
                else:
                    self.assertNotContains(response, action_html)
        transition_barter_request(request_id=barter.pk, actor=self.recipient, status="accepted")
        response = self.client.get(reverse("barters:my_requests"))
        self.assertContains(response, "Accepted")
        self.assertNotContains(response, 'action="' + reverse("barters:accept", args=[barter.pk]) + '"')

    def test_message_html_is_escaped(self):
        self.make_request(message="<script>alert('private')</script>")
        self.client.force_login(self.recipient)
        response = self.client.get(reverse("barters:my_requests"))
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, "<script>alert(")

    def test_detail_dashboard_and_navigation_links(self):
        url = reverse("barters:create", args=[self.requested.pk])
        self.assertContains(self.client.get(self.requested.get_absolute_url()), "Log in to request this skill")
        self.client.force_login(self.sender)
        self.assertContains(self.client.get(self.requested.get_absolute_url()), 'href="' + url + '"')
        self.assertNotContains(self.client.get(self.offered.get_absolute_url()), 'href="' + reverse("barters:create", args=[self.offered.pk]) + '"')
        self.assertContains(self.client.get(reverse("accounts:dashboard")), 'href="' + reverse("barters:my_requests") + '"')

    def test_admin_has_global_authorized_visibility_and_is_read_only(self):
        barter = self.make_request()
        self.sender.is_staff = self.sender.is_superuser = True
        self.sender.save()
        self.stranger.is_staff = self.stranger.is_superuser = True
        self.stranger.save()
        self.client.force_login(self.sender)
        self.assertIn(BarterRequest, admin.site._registry)
        self.assertEqual(self.client.post(reverse("admin:barters_barterrequest_add"), {}).status_code, 403)
        self.assertEqual(self.client.post(reverse("admin:barters_barterrequest_change", args=[barter.pk]), {"status": "accepted"}).status_code, 403)
        self.assertEqual(self.client.post(reverse("admin:barters_barterrequest_delete", args=[barter.pk]), {"post": "yes"}).status_code, 403)
        self.client.force_login(self.stranger)
        response = self.client.get(reverse("admin:barters_barterrequest_changelist"))
        self.assertEqual(response.context["cl"].result_count, 1)
        barter.refresh_from_db()
        self.assertEqual(barter.status, "pending")


class ConcurrentBarterTests(TransactionTestCase):
    def setUp(self):
        self.sender = User.objects.create_user(username="concurrent_sender")
        self.recipient = User.objects.create_user(username="concurrent_recipient")
        self.skill = make_skill(self.recipient)

    def test_simultaneous_duplicate_submissions_create_only_one_pending_request(self):
        barrier = Barrier(2)

        def submit(index):
            close_old_connections()
            try:
                sender = User.objects.get(pk=self.sender.pk)
                barrier.wait(timeout=10)
                try:
                    create_barter_request(sender=sender, requested_skill=self.skill, message=f"Concurrent request {index}")
                    return "created"
                except ValidationError:
                    return "duplicate"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit, range(2)))
        self.assertEqual(sorted(results), ["created", "duplicate"])
        self.assertEqual(BarterRequest.objects.filter(status="pending").count(), 1)

    def test_accept_and_cancel_race_has_exactly_one_winner(self):
        barter = create_barter_request(sender=self.sender, requested_skill=self.skill, message="Concurrent decision")
        barrier = Barrier(2)

        def act(status):
            close_old_connections()
            try:
                actor = User.objects.get(pk=self.sender.pk if status == "cancelled" else self.recipient.pk)
                barrier.wait(timeout=10)
                try:
                    transition_barter_request(request_id=barter.pk, actor=actor, status=status)
                    return "changed"
                except ValidationError:
                    return "final"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(act, ["accepted", "cancelled"]))
        self.assertEqual(sorted(results), ["changed", "final"])
        barter.refresh_from_db()
        self.assertIn(barter.status, ["accepted", "cancelled"])
