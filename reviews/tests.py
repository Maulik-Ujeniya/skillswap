from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, transaction
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from barters.models import BarterRequest, BarterSession
from barters.scheduling_services import propose_session, respond_to_session
from barters.test_scheduling import future_time
from barters.tests import make_skill
from credits.models import CreditTransaction, Wallet
from credits.services import confirm_completion
from credits.tests import CreditFixtures, ended_session
from .forms import ReviewForm
from .models import Review
from .services import submit_review

User = get_user_model()


class ReviewFixtures(CreditFixtures):
    def settled(self, skill=None):
        session = self.ended(skill=skill)
        confirm_completion(session_id=session.pk, actor=self.sender)
        confirm_completion(session_id=session.pk, actor=self.recipient)
        session.refresh_from_db()
        return session

    def submit(self, session, reviewer=None, **kwargs):
        return submit_review(session_id=session.pk, reviewer=reviewer or self.sender,
                             rating=kwargs.get("rating", 5), text=kwargs.get("text", "A helpful lesson."))


class ReviewModelAndServiceTests(ReviewFixtures, TestCase):
    def test_both_participants_can_review_each_other_once(self):
        session = self.settled()
        first = self.submit(session)
        second = self.submit(session, reviewer=self.recipient, rating=4, text="")
        self.assertEqual((first.reviewer, first.recipient), (self.sender, self.recipient))
        self.assertEqual((second.reviewer, second.recipient), (self.recipient, self.sender))
        self.assertEqual(session.reviews.count(), 2)
        self.assertIsNotNone(first.created_at)
        self.assertEqual(second.text, "")

    def test_reviewing_offered_skill_uses_actual_session_participants(self):
        session = self.settled(skill=self.offered)
        review = self.submit(session, reviewer=self.recipient)
        self.assertEqual(review.recipient, self.sender)
        self.assertEqual(session.provider, self.sender)

    def test_rating_boundaries_optional_text_and_whitespace(self):
        session = self.settled()
        first = self.submit(session, rating=1, text="  Good exchange.  ")
        second = self.submit(session, reviewer=self.recipient, rating=5, text="   ")
        self.assertEqual((first.rating, first.text), (1, "Good exchange."))
        self.assertEqual(second.text, "")

    def test_invalid_ratings_and_overlong_text_are_rejected(self):
        session = self.settled()
        for rating in [0, 6, -1, 1.5, True, "4", None]:
            with self.subTest(rating=rating), self.assertRaises(ValidationError):
                self.submit(session, rating=rating)
        with self.assertRaises(ValidationError):
            self.submit(session, text="x" * 2001)
        self.assertFalse(Review.objects.exists())

    def test_exact_maximum_text_is_accepted(self):
        review = self.submit(self.settled(), text="x" * 2000)
        self.assertEqual(len(review.text), 2000)

    def test_duplicate_review_is_rejected_without_modification(self):
        session = self.settled()
        original = self.submit(session, rating=3)
        with self.assertRaisesMessage(ValidationError, "already reviewed"):
            self.submit(session, rating=1, text="Changed")
        original.refresh_from_db()
        self.assertEqual(original.rating, 3)
        self.assertEqual(Review.objects.count(), 1)

    def test_one_review_per_session_allows_another_completed_session(self):
        self.submit(self.settled(), rating=4)
        self.submit(self.settled(), rating=2)
        self.assertEqual(self.recipient.received_reviews.count(), 2)

    def test_unrelated_user_including_superuser_cannot_review(self):
        session = self.settled()
        self.stranger.is_superuser = self.stranger.is_staff = True
        self.stranger.save()
        with self.assertRaises(PermissionDenied):
            self.submit(session, reviewer=self.stranger)
        self.assertFalse(Review.objects.exists())

    def test_model_rejects_self_review_and_wrong_recipient(self):
        session = self.settled()
        for recipient in [self.sender, self.stranger]:
            with self.subTest(recipient=recipient.pk), self.assertRaises(ValidationError):
                Review.objects.create(session=session, reviewer=self.sender, recipient=recipient, rating=5)
        self.assertFalse(Review.objects.exists())

    def test_pending_declined_and_confirmed_uncompleted_sessions_rejected(self):
        proposal = propose_session(request_id=self.accepted.pk, proposer=self.sender,
            delivered_skill=self.requested, duration_hours=1, scheduled_for=future_time())
        for status in ["pending", "declined", "confirmed"]:
            BarterSession.objects.filter(pk=proposal.pk).update(status=status)
            with self.subTest(status=status), self.assertRaises(ValidationError):
                self.submit(proposal)
        self.assertFalse(Review.objects.exists())

    def test_one_completion_confirmation_is_not_enough(self):
        session = self.ended()
        confirm_completion(session_id=session.pk, actor=self.sender)
        with self.assertRaises(ValidationError):
            self.submit(session)

    def test_insufficient_credit_settlement_cannot_be_reviewed(self):
        session = self.ended(hours=6)
        confirm_completion(session_id=session.pk, actor=self.recipient)
        with self.assertRaises(ValidationError):
            confirm_completion(session_id=session.pk, actor=self.sender)
        with self.assertRaises(ValidationError):
            self.submit(session)
        self.assert_balances()

    def test_settlement_flag_without_matching_ledger_is_not_enough(self):
        session = self.ended()
        BarterSession.objects.filter(pk=session.pk).update(
            provider_completed_at=timezone.now(), learner_completed_at=timezone.now(), settled_at=timezone.now())
        with self.assertRaisesMessage(ValidationError, "matching successful credit transfer"):
            self.submit(session)
        self.assertFalse(Review.objects.exists())

    def test_mismatched_ledger_amounts_rejected(self):
        session = self.settled()
        CreditTransaction.objects.filter(session=session, kind="earned").update(amount=1)
        with self.assertRaises(ValidationError):
            self.submit(session)

    def test_legacy_session_and_missing_session_cannot_be_reviewed(self):
        session = BarterSession.objects.create(barter_request=self.accepted, proposed_by=self.sender,
            scheduled_for=timezone.now(), status="confirmed")
        with self.assertRaises(PermissionDenied):
            self.submit(session)
        with self.assertRaises(ValidationError):
            Review.objects.create(reviewer=self.sender, recipient=self.recipient, rating=5)

    def test_model_and_queryset_mutations_are_blocked(self):
        review = self.submit(self.settled())
        review.rating = 1
        with self.assertRaises(ValidationError):
            review.save()
        with self.assertRaises(ValidationError):
            review.delete()
        with self.assertRaises(ValidationError):
            Review.objects.filter(pk=review.pk).update(text="Changed")
        with self.assertRaises(ValidationError):
            Review.objects.all().delete()
        with self.assertRaises(ValidationError):
            Review.objects.bulk_update([review], ["rating"])
        with self.assertRaises(ValidationError):
            Review.objects.bulk_create([review])
        review.refresh_from_db()
        self.assertEqual(review.rating, 5)

    def test_database_constraints_prevent_duplicate_self_and_out_of_range(self):
        session = self.settled()
        self.submit(session)
        cases = [
            dict(reviewer=self.sender, recipient=self.recipient, rating=5),
            dict(reviewer=self.recipient, recipient=self.recipient, rating=5),
            dict(reviewer=self.recipient, recipient=self.sender, rating=6),
            dict(reviewer=self.recipient, recipient=self.sender, rating=0),
        ]
        for values in cases:
            with self.subTest(values=values), self.assertRaises(IntegrityError), transaction.atomic():
                # The base manager intentionally bypasses application validation to exercise DB constraints.
                Review._base_manager.bulk_create([Review(session=session, **values)])

    def test_review_does_not_change_session_or_wallet_records(self):
        session = self.settled()
        before = [list(model.objects.order_by("pk").values()) for model in [BarterRequest, BarterSession, Wallet, CreditTransaction]]
        self.submit(session)
        self.assertEqual(before, [list(model.objects.order_by("pk").values()) for model in [BarterRequest, BarterSession, Wallet, CreditTransaction]])

    def test_existing_barter_deletion_preserves_published_review(self):
        session = self.settled()
        review = self.submit(session)
        self.accepted.delete()
        review.refresh_from_db()
        self.assertIsNone(review.session_id)
        self.assertEqual(review.rating, 5)
        self.assertEqual(review.recipient, self.recipient)


class ReviewViewTests(ReviewFixtures, TestCase):
    def setUp(self):
        self.session = self.settled()
        self.url = reverse("reviews:create", args=[self.session.pk])
        self.client.force_login(self.sender)

    def test_form_explains_public_immutable_review(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Review recipient")
        self.assertContains(response, "will be public")
        self.assertContains(response, "cannot be edited or deleted")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertFalse(Review.objects.exists())

    def test_post_ignores_forged_identity_session_and_timestamp(self):
        response = self.client.post(self.url, {"rating": 4, "text": "Friendly teacher.",
            "reviewer": self.stranger.pk, "recipient": self.sender.pk, "session": 999999,
            "created_at": "2000-01-01"}, follow=True)
        self.assertRedirects(response, reverse("reviews:profile", args=[self.recipient.pk]))
        review = Review.objects.get()
        self.assertEqual((review.reviewer, review.recipient, review.session), (self.sender, self.recipient, self.session))
        self.assertNotEqual(review.created_at.year, 2000)
        self.assertContains(response, "Your review has been published.")

    def test_invalid_form_and_optional_written_review(self):
        for data in [{"rating": ""}, {"rating": "6"}, {"rating": "2.5"}, {"rating": "3", "text": "x" * 2001}]:
            response = self.client.post(self.url, data)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
        self.assertFalse(Review.objects.exists())
        self.assertEqual(self.client.post(self.url, {"rating": "3"}).status_code, 302)
        self.assertEqual(Review.objects.get().text, "")

    def test_guest_outsider_and_staff_permissions(self):
        guest = Client()
        self.assertEqual(guest.get(self.url).status_code, 302)
        self.assertEqual(guest.post(self.url, {"rating": 5}).status_code, 302)
        self.stranger.is_superuser = self.stranger.is_staff = True
        self.stranger.save()
        self.client.force_login(self.stranger)
        for method in [self.client.get, self.client.post]:
            self.assertEqual(method(self.url, {"rating": 5}).status_code, 404)

    def test_duplicate_submission_get_and_post_return_conflict(self):
        self.submit(self.session)
        for method in [self.client.get, self.client.post]:
            response = method(self.url, {"rating": 1})
            self.assertEqual(response.status_code, 409)
            self.assertContains(response, "already reviewed", status_code=409)
        self.assertEqual(Review.objects.get().rating, 5)

    def test_csrf_required_for_review_submission(self):
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.sender)
        self.assertEqual(secure.post(self.url, {"rating": 5}).status_code, 403)
        secure.get(self.url)
        response = secure.post(self.url, {"rating": 5, "csrfmiddlewaretoken": secure.cookies["csrftoken"].value})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Review.objects.count(), 1)

    def test_unsettled_session_is_conflict_and_has_no_review_action(self):
        unsettled = self.ended()
        url = reverse("reviews:create", args=[unsettled.pk])
        for method in [self.client.get, self.client.post]:
            self.assertEqual(method(url, {"rating": 5}).status_code, 409)
        response = self.client.get(reverse("barters:sessions", args=[self.accepted.pk]))
        self.assertNotContains(response, 'href="' + url + '"')

    def test_review_action_visible_until_current_participant_submits(self):
        sessions_url = reverse("barters:sessions", args=[self.accepted.pk])
        response = self.client.get(sessions_url)
        self.assertContains(response, 'href="' + self.url + '"')
        self.assertContains(response, "Review the other participant")
        self.submit(self.session)
        response = self.client.get(sessions_url)
        self.assertNotContains(response, 'href="' + self.url + '"')
        self.assertContains(response, "Review submitted.")
        self.client.force_login(self.recipient)
        self.assertContains(self.client.get(sessions_url), 'href="' + self.url + '"')

    def test_missing_session_unsupported_methods_and_no_mutation_routes(self):
        self.assertEqual(self.client.get(reverse("reviews:create", args=[999999])).status_code, 404)
        for method in [self.client.put, self.client.patch, self.client.delete]:
            self.assertEqual(method(self.url).status_code, 405)
        self.submit(self.session)
        for suffix in ["edit/", "delete/"]:
            self.assertEqual(self.client.post(self.url + suffix).status_code, 404)

    def test_session_deleted_during_submission_returns_not_found(self):
        with patch("reviews.views.submit_review", side_effect=BarterSession.DoesNotExist):
            self.assertEqual(self.client.post(self.url, {"rating": 5}).status_code, 404)
        self.assertFalse(Review.objects.exists())

    def test_admin_cannot_add_edit_delete_or_bulk_delete(self):
        review = self.submit(self.session)
        model_admin = admin.site._registry[Review]
        request = type("Request", (), {"user": self.sender, "GET": {}})()
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request, review))
        self.assertFalse(model_admin.has_delete_permission(request, review))
        self.assertFalse(model_admin.get_actions(request))


class PublicReviewDisplayTests(ReviewFixtures, TestCase):
    def test_public_profile_average_count_and_recipient_scoping(self):
        session = self.settled()
        self.submit(session, rating=5)
        self.submit(session, reviewer=self.recipient, rating=1, text="Different recipient")
        self.submit(self.settled(), rating=3, text="A second session")
        response = self.client.get(reverse("reviews:profile", args=[self.recipient.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "4.0 / 5 stars")
        self.assertContains(response, "2 reviews")
        self.assertContains(response, "A second session")
        self.assertNotContains(response, "Different recipient")

    def test_no_reviews_empty_state_and_missing_or_inactive_member(self):
        url = reverse("reviews:profile", args=[self.stranger.pk])
        response = self.client.get(url)
        self.assertContains(response, "No ratings yet.")
        self.assertContains(response, "No reviews yet.")
        self.assertNotContains(response, "0.0 / 5")
        self.stranger.is_active = False
        self.stranger.save()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(reverse("reviews:profile", args=[999999])).status_code, 404)

    def test_reviews_are_escaped_and_private_data_not_published(self):
        self.recipient.email = "private-email@example.com"
        self.recipient.save()
        profile = self.recipient.profile
        profile.bio, profile.location = "Private biography", "Private location"
        profile.save()
        session = self.settled()
        self.submit(session, text="<script>alert('x')</script>")
        response = self.client.get(reverse("reviews:profile", args=[self.recipient.pk]))
        self.assertContains(response, "&lt;script&gt;")
        for private in ["<script>alert", self.recipient.email, profile.bio, profile.location, self.accepted.message, session.skill_title]:
            self.assertNotContains(response, private)
        self.assertNotContains(response, 'href="' + reverse("barters:sessions", args=[self.accepted.pk]) + '"')

    def test_newest_first_rating_only_and_invalid_page(self):
        first = self.submit(self.settled(), text="Older review")
        second = self.submit(self.settled(), rating=2, text="")
        response = self.client.get(reverse("reviews:profile", args=[self.recipient.pk]), {"page": "bad"})
        self.assertEqual(list(response.context["page_obj"]), [second, first])
        self.assertContains(response, "Rating only.")
        self.assertContains(response, "2 / 5 stars")

    def test_profile_and_skill_links_are_discoverable_and_private_edit_stays_protected(self):
        profile_url = reverse("reviews:profile", args=[self.recipient.pk])
        self.assertContains(self.client.get(self.requested.get_absolute_url()), 'href="' + profile_url + '"')
        self.assertContains(self.client.get(reverse("skills:list")), 'href="' + profile_url + '"')
        self.client.force_login(self.recipient)
        self.assertContains(self.client.get(reverse("accounts:profile")), 'href="' + profile_url + '"')
        self.assertEqual(self.client.post(profile_url, {"bio": "Hacked"}).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("accounts:profile_edit")).status_code, 302)


class ConcurrentReviewTests(TransactionTestCase):
    def test_duplicate_concurrent_submissions_have_one_winner(self):
        learner = User.objects.create_user(username="review_learner")
        provider = User.objects.create_user(username="review_provider")
        skill = make_skill(provider)
        barter = BarterRequest.objects.create(sender=learner, recipient=provider, requested_skill=skill,
                                              message="Concurrent review test", status="accepted")
        session = ended_session(barter, learner, skill, 1)
        confirm_completion(session_id=session.pk, actor=learner)
        confirm_completion(session_id=session.pk, actor=provider)
        barrier = Barrier(2)

        def submit(rating):
            close_old_connections()
            try:
                actor = User.objects.get(pk=learner.pk)
                barrier.wait(timeout=15)
                try:
                    submit_review(session_id=session.pk, reviewer=actor, rating=rating)
                    return "created"
                except ValidationError:
                    return "duplicate"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit, [4, 5]))
        self.assertEqual(sorted(results), ["created", "duplicate"])
        self.assertEqual(Review.objects.count(), 1)
