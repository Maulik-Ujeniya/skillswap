"""Timezone UX against isolated PostgreSQL fixtures; no live mail or clock changes."""
from datetime import datetime, timedelta, timezone as datetime_timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import EmailVerification
from credits.models import CreditTransaction, Wallet
from credits.services import confirm_completion
from credits.tests import CreditFixtures
from notifications.models import Notification
from .models import BarterSession
from .scheduling_forms import SessionProposalForm
from .scheduling_services import propose_session, respond_to_session
from .scheduling_timezones import DEFAULT_TIMEZONE, SESSION_TIMEZONE_KEY

UTC = datetime_timezone.utc
NOW = datetime(2035, 1, 10, 12, tzinfo=UTC)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SchedulingTimezoneTests(CreditFixtures, TestCase):
    def setUp(self):
        self.client.force_login(self.sender)
        # Keep the disposable login valid when boundary tests mock the 2035 clock.
        session = self.client.session
        session.set_expiry(datetime(2040, 1, 1, tzinfo=UTC))
        session.save()
        self.url = reverse("barters:sessions", args=[self.accepted.pk])

    def data(self, value="2035-01-11T00:15", zone="Asia/Kolkata", **extra):
        return {"scheduled_for": value, "input_timezone": zone,
                "delivered_skill": self.requested.pk, "duration_hours": 2, **extra}

    def prefer(self, zone, client=None):
        session = (client or self.client).session
        session[SESSION_TIMEZONE_KEY] = zone
        session.save()

    def form(self, data):
        return SessionProposalForm(data=data, barter=self.accepted, display_zone="Asia/Kolkata")

    def proposal(self, hours=2, skill=None):
        with patch("django.utils.timezone.now", return_value=NOW):
            proposal = propose_session(request_id=self.accepted.pk, proposer=self.sender,
                delivered_skill=skill or self.requested, duration_hours=hours,
                scheduled_for=datetime(2035, 1, 11, 18, 30, tzinfo=UTC))
            return respond_to_session(session_id=proposal.pk, actor=self.recipient, status="confirmed")

    def test_missing_or_invalid_saved_preference_falls_back_without_global_activation(self):
        for value in (None, "not/a/zone", "../../private", ["UTC"]):
            self.prefer(value)
            response = self.client.get(self.url)
            self.assertEqual(response.context["time_zone"], DEFAULT_TIMEZONE)
            self.assertContains(response, "Session date and time (Asia/Kolkata)")
            self.assertContains(response, 'name="input_timezone" value="Asia/Kolkata"')
            self.assertContains(response, "Device detection is optional")
        self.assertEqual(timezone.get_current_timezone_name(), "UTC")

    def test_explicit_preference_is_post_csrf_protected_and_not_a_proposal(self):
        notification_count = Notification.objects.count()
        response = self.client.post(self.url, {"action": "timezone", "display_timezone": "Europe/London",
                                                "next": "https://evil.example/"})
        self.assertRedirects(response, self.url)
        self.assertEqual(self.client.session[SESSION_TIMEZONE_KEY], "Europe/London")
        self.assertFalse(BarterSession.objects.exists())
        self.assertEqual(Notification.objects.count(), notification_count)
        self.assertEqual(mail.outbox, [])
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.sender)
        self.assertEqual(protected.post(self.url, {"action": "timezone", "display_timezone": "UTC"}).status_code, 403)
        self.assertNotIn(SESSION_TIMEZONE_KEY, protected.session)

    def test_invalid_preference_and_get_parameters_do_not_change_saved_zone(self):
        self.prefer("Asia/Kolkata")
        response = self.client.post(self.url, {"action": "timezone", "display_timezone": "Mars/Olympus"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("display_timezone", response.context["timezone_form"].errors)
        response = self.client.get(self.url, {"display_timezone": "UTC", "action": "timezone"})
        self.assertEqual(response.context["time_zone"], "Asia/Kolkata")
        self.assertEqual(self.client.session[SESSION_TIMEZONE_KEY], "Asia/Kolkata")
        self.assertFalse(BarterSession.objects.exists())

    def test_unknown_action_is_bad_request_without_writes(self):
        before = Notification.objects.count()
        response = self.client.post(self.url, self.data(action="invented"))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(BarterSession.objects.exists())
        self.assertEqual(Notification.objects.count(), before)
        self.assertNotIn(SESSION_TIMEZONE_KEY, self.client.session)

    def test_participants_have_independent_display_preferences_for_same_instant(self):
        proposal = self.proposal()
        second = Client()
        second.force_login(self.recipient)
        self.prefer("America/New_York", second)
        first = self.client.get(self.url)
        other = second.get(self.url)
        self.assertContains(first, "12 Jan 2035, 00:00")
        self.assertContains(first, "Asia/Kolkata (UTC+0530)")
        self.assertContains(other, "11 Jan 2035, 13:30")
        self.assertContains(other, "America/New_York (UTC-0500)")
        proposal.refresh_from_db()
        self.assertEqual(proposal.scheduled_for, datetime(2035, 1, 11, 18, 30, tzinfo=UTC))

    def test_kolkata_midnight_input_is_previous_utc_day_and_is_aware(self):
        form = self.form(self.data())
        with patch("django.utils.timezone.now", return_value=NOW):
            self.assertTrue(form.is_valid(), form.errors)
        value = form.cleaned_data["scheduled_for"]
        self.assertEqual(value, datetime(2035, 1, 10, 18, 45, tzinfo=UTC))
        self.assertTrue(timezone.is_aware(value))
        self.assertEqual(value.utcoffset(), timedelta(0))

    def test_view_converts_input_in_tab_zone_even_if_preference_changed(self):
        self.prefer("America/New_York")
        with patch("django.utils.timezone.now", return_value=NOW):
            response = self.client.post(self.url, self.data())
        self.assertRedirects(response, self.url)
        proposal = BarterSession.objects.get()
        self.assertEqual(proposal.scheduled_for, datetime(2035, 1, 10, 18, 45, tzinfo=UTC))
        self.assertEqual(self.client.session[SESSION_TIMEZONE_KEY], "America/New_York")

    def test_invalid_form_retains_timezone_values_and_errors(self):
        response = self.client.post(self.url, self.data("2035-02-30T12:00", "Asia/Tokyo", duration_hours=9))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["time_zone"], "Asia/Tokyo")
        self.assertIn("scheduled_for", response.context["form"].errors)
        self.assertContains(response, 'value="2035-02-30T12:00"')
        self.assertContains(response, 'name="input_timezone" value="Asia/Tokyo"')
        self.assertFalse(BarterSession.objects.exists())

    def test_exact_now_rejected_and_one_minute_future_accepted_after_conversion(self):
        with patch("django.utils.timezone.now", return_value=NOW):
            for value, expected in (("2035-01-10T17:29", False), ("2035-01-10T17:30", False), ("2035-01-10T17:31", True)):
                form = self.form(self.data(value))
                self.assertEqual(form.is_valid(), expected, form.errors)

    def test_invalid_zone_format_and_offset_injection_are_rejected(self):
        values = [self.data(zone="Invalid/Zone"), self.data("2035-01-11T00:15Z"),
                  self.data("2035-01-11T00:15+05:30"), self.data("2035-01-11 00:15"),
                  self.data("2035-02-30T10:00"), self.data("2035-01-11T25:00")]
        for data in values:
            with self.subTest(data=data):
                self.assertFalse(self.form(data).is_valid())
                self.assertEqual(self.client.post(self.url, data).status_code, 200)
        self.assertFalse(BarterSession.objects.exists())

    def test_daylight_saving_gaps_and_repeated_times_fail_safely(self):
        for value in ("2035-03-11T02:30", "2035-11-04T01:30"):
            form = self.form(self.data(value, "America/New_York"))
            with patch("django.utils.timezone.now", return_value=NOW):
                self.assertFalse(form.is_valid())
            self.assertEqual(form.errors.as_data()["scheduled_for"][0].code, "ambiguous_timezone")

    def test_valid_dst_seasons_and_non_hour_offsets_convert_correctly(self):
        for value, zone, expected in [
            ("2035-07-10T12:00", "America/New_York", datetime(2035, 7, 10, 16, tzinfo=UTC)),
            ("2035-01-11T12:00", "America/New_York", datetime(2035, 1, 11, 17, tzinfo=UTC)),
            ("2035-01-11T12:00", "Asia/Kathmandu", datetime(2035, 1, 11, 6, 15, tzinfo=UTC)),
        ]:
            form = self.form(self.data(value, zone))
            with patch("django.utils.timezone.now", return_value=NOW):
                self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(form.cleaned_data["scheduled_for"], expected)

    def test_canada_central_historical_and_current_rules_match_django_and_form(self):
        # Keep independent known historical anchors, but don't freeze future law:
        # IANA 2026e removed Winnipeg's future seasonal changes. Linux may prefer
        # older system TZif files over the tzdata package used on Windows.
        cases = [
            ("2025-01-11T12:00", "Canada/Central", datetime(2025, 1, 11, 18, tzinfo=UTC)),
            ("2025-07-11T12:00", "Canada/Central", datetime(2025, 7, 11, 17, tzinfo=UTC)),
            ("2026-01-11T12:00", "Canada/Central", datetime(2026, 1, 11, 18, tzinfo=UTC)),
            ("2026-07-11T12:00", "Canada/Central", datetime(2026, 7, 11, 17, tzinfo=UTC)),
            ("2035-01-11T12:00", "Asia/Kolkata", datetime(2035, 1, 11, 6, 30, tzinfo=UTC)),
            ("2035-01-11T12:00", "UTC", datetime(2035, 1, 11, 12, tzinfo=UTC)),
        ]
        for value in ("2035-01-11T12:00", "2035-07-11T12:00"):
            local = datetime.fromisoformat(value).replace(tzinfo=ZoneInfo("Canada/Central"))
            cases.append((value, "Canada/Central", local.astimezone(UTC)))
        for value, zone, expected in cases:
            with self.subTest(value=value, zone=zone):
                local = datetime.fromisoformat(value).replace(tzinfo=ZoneInfo(zone))
                self.assertEqual(local.astimezone(UTC), expected)
                self.assertEqual(timezone.localtime(expected, ZoneInfo(zone)), local)
                form = self.form(self.data(value, zone))
                with patch("django.utils.timezone.now", return_value=datetime(2024, 1, 1, tzinfo=UTC)):
                    self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.fields["scheduled_for"].display_zone, zone)
                cleaned = form.cleaned_data["scheduled_for"]
                self.assertEqual(cleaned, expected)
                self.assertEqual(cleaned.utcoffset(), timedelta(0))
                self.assertEqual(timezone.localtime(cleaned, ZoneInfo(zone)).replace(tzinfo=None),
                                 datetime.fromisoformat(value))

    def test_canada_central_historical_dst_gaps_and_folds_are_rejected(self):
        for value in ("2025-03-09T02:30", "2025-11-02T01:30", "2026-03-08T02:30"):
            with self.subTest(value=value):
                form = self.form(self.data(value, "Canada/Central"))
                with patch("django.utils.timezone.now", return_value=datetime(2024, 1, 1, tzinfo=UTC)):
                    self.assertFalse(form.is_valid())
                self.assertEqual(form.errors.as_data()["scheduled_for"][0].code, "ambiguous_timezone")

    def test_future_canada_transition_times_follow_available_iana_rules(self):
        zone = ZoneInfo("Canada/Central")
        for value in ("2026-11-01T01:30", "2035-03-11T02:30", "2035-11-04T01:30"):
            with self.subTest(value=value):
                local = datetime.fromisoformat(value)
                # Independently enumerate UTC round trips: zero means a gap,
                # two distinct instants mean a fold, one means an ordinary time.
                candidates = set()
                for fold in (0, 1):
                    instant = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
                    if instant.astimezone(zone).replace(tzinfo=None) == local:
                        candidates.add(instant)
                form = self.form(self.data(value, zone.key))
                with patch("django.utils.timezone.now", return_value=datetime(2024, 1, 1, tzinfo=UTC)):
                    self.assertEqual(form.is_valid(), len(candidates) == 1, form.errors)
                if len(candidates) == 1:
                    self.assertEqual(form.cleaned_data["scheduled_for"], next(iter(candidates)))
                else:
                    self.assertEqual(form.errors.as_data()["scheduled_for"][0].code, "ambiguous_timezone")

    def test_canada_kolkata_and_utc_proposals_persist_the_same_cleaned_instant(self):
        balances = list(Wallet.objects.order_by("pk").values_list("balance", flat=True))
        value = "2035-01-11T12:00"
        for zone in ("Canada/Central", "Asia/Kolkata", "UTC"):
            local = datetime.fromisoformat(value).replace(tzinfo=ZoneInfo(zone))
            expected = local.astimezone(UTC)
            with self.subTest(zone=zone), patch("django.utils.timezone.now", return_value=NOW):
                response = self.client.post(self.url, self.data(value, zone))
                self.assertRedirects(response, self.url)
                proposal = BarterSession.objects.latest("pk")
                proposal.refresh_from_db()
                self.assertEqual(proposal.scheduled_for, expected)
                self.assertEqual(proposal.scheduled_for.utcoffset(), timedelta(0))
                self.assertEqual(timezone.localtime(proposal.scheduled_for, ZoneInfo(zone)).replace(tzinfo=None),
                                 datetime.fromisoformat(value))
                self.assertEqual(proposal.ends_at, expected + timedelta(hours=2))
                self.assertIsNone(proposal.settled_at)
        self.assertEqual(BarterSession.objects.count(), 3)
        self.assertEqual(list(Wallet.objects.order_by("pk").values_list("balance", flat=True)), balances)

    def test_cards_show_start_end_duration_status_and_eligibility(self):
        proposal = self.proposal()
        response = self.client.get(self.url)
        self.assertContains(response, "Local start:")
        self.assertContains(response, "12 Jan 2035, 00:00")
        self.assertContains(response, "12 Jan 2035, 02:00")
        self.assertContains(response, "Local end")
        self.assertContains(response, "Completion confirmation is eligible from")
        self.assertContains(response, "only after both participants agree")
        self.assertContains(response, 'data-state="confirmed"')
        self.assertContains(response, "2 hours")
        self.assertContains(response, 'datetime="2035-01-12T02:00:00+05:30"')
        self.assertNotContains(response, 'action="' + reverse("credits:complete", args=[proposal.pk]) + '"')

    def test_dst_end_display_is_elapsed_duration_without_changing_model_arithmetic(self):
        # These instants span New York's spring-forward gap (2 real hours = 3 clock hours).
        proposal = self.proposal()
        BarterSession.objects.filter(pk=proposal.pk).update(scheduled_for=datetime(2035, 3, 11, 6, 30, tzinfo=UTC))
        self.prefer("America/New_York")
        response = self.client.get(self.url)
        self.assertContains(response, "11 Mar 2035, 01:30")
        self.assertContains(response, "11 Mar 2035, 04:30")
        self.assertContains(response, "UTC-0500")
        self.assertContains(response, "UTC-0400")
        self.assertContains(response, "2 hours")

    def test_server_blocks_early_completion_and_exact_end_allows_both_once(self):
        proposal = self.proposal()
        complete = reverse("credits:complete", args=[proposal.pk])
        for zone in ("Asia/Kolkata", "Pacific/Kiritimati", "America/Los_Angeles"):
            self.prefer(zone)
            with patch("django.utils.timezone.now", return_value=proposal.ends_at - timedelta(microseconds=1)):
                self.assertEqual(self.client.post(complete).status_code, 409)
                self.assertNotContains(self.client.get(self.url), 'action="' + complete + '"')
        self.assert_balances()
        with patch("django.utils.timezone.now", return_value=proposal.ends_at):
            self.assertContains(self.client.get(self.url), 'action="' + complete + '"')
            self.assertEqual(self.client.post(complete).status_code, 302)
            self.assert_balances()
            self.client.force_login(self.recipient)
            self.assertEqual(self.client.post(complete).status_code, 302)
            self.assert_balances(sender=3, recipient=7)
            self.assertEqual(self.client.post(complete).status_code, 409)
        self.assertEqual(CreditTransaction.objects.filter(session=proposal).count(), 2)
        self.assertEqual(Notification.objects.filter(event_type="session_settled").count(), 1)

    def test_offered_skill_roles_and_exactly_once_transfer_unchanged(self):
        proposal = self.proposal(skill=self.offered)
        with patch("django.utils.timezone.now", return_value=proposal.ends_at):
            confirm_completion(session_id=proposal.pk, actor=self.recipient)
            self.assert_balances()
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        self.assert_balances(sender=7, recipient=3)
        with self.assertRaises(ValidationError):
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        self.assertEqual(CreditTransaction.objects.filter(session=proposal).count(), 2)

    def test_preference_and_proposal_actions_keep_existing_permissions(self):
        guest = Client()
        for client, expected in ((guest, 302), (self.client, 404)):
            if client is self.client:
                client.force_login(self.stranger)
            self.assertEqual(client.post(self.url, {"action": "timezone", "display_timezone": "UTC"}).status_code, expected)
            self.assertEqual(client.post(self.url, self.data()).status_code, expected)
            self.assertNotIn(SESSION_TIMEZONE_KEY, client.session)
        self.assertFalse(BarterSession.objects.exists())

    def test_timezone_display_gets_do_not_modify_business_records_or_send_mail(self):
        self.proposal()
        models = (BarterSession, Wallet, CreditTransaction, Notification)
        before = [list(model.objects.order_by("pk").values()) for model in models]
        for zone in ("Asia/Kolkata", "UTC", "Europe/London"):
            self.prefer(zone)
            self.client.get(self.url)
        self.assertEqual(before, [list(model.objects.order_by("pk").values()) for model in models])
        self.assertEqual(mail.outbox, [])

    def test_notification_email_keeps_existing_utc_instant_and_recipients(self):
        for actor in (self.sender, self.recipient):
            EmailVerification.objects.create(user=actor, email=actor.email,
                verified_at=timezone.now(), legacy_access=False)
        self.prefer("Pacific/Auckland")
        with patch("django.utils.timezone.now", return_value=NOW), self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(self.url, self.data()).status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.recipient.email])
        self.assertIn("10 Jan 2035 at 18:45 UTC", mail.outbox[0].body)
        self.assertEqual(timezone.get_current_timezone_name(), "UTC")
