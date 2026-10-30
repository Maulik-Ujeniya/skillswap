"""Administrative identity protections; synthetic accounts and mocked OAuth only."""
from django.contrib import admin
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from allauth.socialaccount.models import SocialAccount, SocialApp, SocialToken

from .test_google_auth import GOOGLE_SETTINGS, GoogleFlowMixin

User = get_user_model()


@override_settings(**GOOGLE_SETTINGS)
class SocialAdminSecurityTests(GoogleFlowMixin, TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("identity_owner", email="owner@example.com")
        self.member = User.objects.create_user("ordinary_member")
        self.staff = User.objects.create_user("support_staff", is_staff=True)
        self.root = User.objects.create_superuser("technical_admin", password="fixture-password")
        self.account = SocialAccount.objects.create(user=self.owner, provider="google", uid="fixture-subject")
        self.url = reverse("admin:socialaccount_socialaccount_change", args=[self.account.pk])

    def grant_all(self):
        self.staff.user_permissions.add(*Permission.objects.filter(content_type__app_label="socialaccount"))

    def test_member_and_unpermissioned_staff_cannot_view_or_change(self):
        for user, status in ((self.member, 302), (self.staff, 403)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.url).status_code, status)
                self.assertEqual(self.client.post(self.url, {"user": self.root.pk}).status_code, status)
        self.account.refresh_from_db()
        self.assertEqual(self.account.user_id, self.owner.pk)

    def test_permissioned_staff_and_superuser_cannot_forge_reassignment(self):
        self.grant_all()
        for actor in (self.staff, self.root):
            self.client.force_login(actor)
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, 'name="user"')
            for target in (self.staff, self.member, self.root):
                with self.subTest(actor=actor.username, target=target.username):
                    response = self.client.post(self.url, {"user": target.pk, "user_id": target.pk,
                        "provider": "google", "uid": "replacement", "_save": "Save"})
                    self.assertEqual(response.status_code, 403)
                    self.account.refresh_from_db()
                    self.assertEqual((self.account.user_id, self.account.uid), (self.owner.pk, "fixture-subject"))

    def test_add_delete_and_bulk_actions_cannot_modify_identities(self):
        self.grant_all()
        for actor in (self.staff, self.root):
            self.client.force_login(actor)
            self.assertEqual(self.client.post(reverse("admin:socialaccount_socialaccount_add"),
                {"user": self.root.pk, "provider": "google", "uid": "new-subject"}).status_code, 403)
            self.assertEqual(self.client.post(reverse("admin:socialaccount_socialaccount_delete", args=[self.account.pk]),
                {"post": "yes"}).status_code, 403)
            self.client.post(reverse("admin:socialaccount_socialaccount_changelist"),
                {"action": "delete_selected", "_selected_action": [self.account.pk], "post": "yes"})
            self.assertEqual(SocialAccount.objects.count(), 1)

    def test_view_only_permission_allows_oversight_without_sensitive_payload(self):
        self.staff.user_permissions.add(Permission.objects.get(codename="view_socialaccount"))
        self.account.extra_data = {"private_fixture": "not-for-support-display"}
        self.account.save()
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(self.url), "identity_owner")
        self.assertNotContains(self.client.get(self.url), "not-for-support-display")
        self.assertEqual(self.client.post(self.url, {"user": self.root.pk}).status_code, 403)

    def test_credential_admin_has_no_staff_access_or_writing_routes(self):
        self.grant_all()
        self.client.force_login(self.staff)
        for model in (SocialApp, SocialToken):
            self.assertEqual(self.client.get(reverse(f"admin:socialaccount_{model._meta.model_name}_changelist")).status_code, 403)
            model_admin = admin.site._registry[model]
            from django.test import RequestFactory
            request = RequestFactory().get("/admin/")
            request.user = self.root
            self.assertFalse(model_admin.has_add_permission(request))
            self.assertFalse(model_admin.has_change_permission(request))
            self.assertFalse(model_admin.has_delete_permission(request))

    def test_original_exploit_rejected_and_google_login_keeps_original_owner(self):
        self.grant_all()
        self.client.force_login(self.staff)
        balances = list(User.objects.order_by("pk").values_list("pk", "wallet__balance", "password", "is_superuser"))
        self.assertEqual(self.client.post(self.url, {"user": self.root.pk, "provider": "google",
            "uid": self.account.uid, "extra_data": "{}"}).status_code, 403)
        browser = Client()
        response = self.callback(client=browser, sub=self.account.uid, email=self.owner.email)
        self.assertRedirects(response, reverse("accounts:dashboard"), fetch_redirect_response=False)
        self.assertEqual(int(browser.session[SESSION_KEY]), self.owner.pk)
        self.assertEqual(list(User.objects.order_by("pk").values_list("pk", "wallet__balance", "password", "is_superuser")), balances)
        self.account.refresh_from_db()
        self.assertEqual(self.account.user_id, self.owner.pk)
