"""Synthetic IPs and isolated PostgreSQL fixtures; no real proxy or provider traffic."""
from django.contrib.auth import SESSION_KEY, get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings

from core import test_deployment
from .client_ip import client_ip
from .email_services import digest, request_allowed
from .models import EmailRateLimit


class ClientIPTests(SimpleTestCase):
    def request(self, peer="192.0.2.1", header="198.51.100.1", **meta):
        return RequestFactory().get("/", REMOTE_ADDR=peer, HTTP_X_FORWARDED_FOR=header, **meta)

    @override_settings(TRUST_PROXY_CLIENT_IP=False)
    def test_direct_addresses_are_canonical_and_ignore_headers(self):
        for peer, expected in (("192.0.2.1", "192.0.2.1"), ("2001:0db8:0:0::1", "2001:db8::1"),
                               ("::ffff:192.0.2.1", "192.0.2.1")):
            self.assertEqual(client_ip(self.request(peer, "garbage", HTTP_X_REAL_IP="203.0.113.1")), expected)

    @override_settings(TRUST_PROXY_CLIENT_IP=False)
    def test_missing_or_ambiguous_socket_addresses_are_denied(self):
        for peer in (None, "", "unknown", "192.0.2.1:80", "[2001:db8::1]", "fe80::1%eth0", "192.000.2.1"):
            with self.subTest(peer=peer):
                self.assertIsNone(client_ip(self.request(peer)))

    def test_configuration_requires_explicit_safe_networks_and_opt_in(self):
        loader = test_deployment.ProductionSettingsTests().load
        self.assertFalse(loader()["TRUST_PROXY_CLIENT_IP"])
        for extra in ({"DJANGO_TRUST_PROXY_CLIENT_IP": "true"},
                *({"DJANGO_TRUSTED_PROXY_CIDRS": value} for value in
                  ("*", "0.0.0.0/0", "::/0", "10.1.2.3/8", "bad", "10.0.0.0/8,", "::ffff:0:0/96", "fe80::1%eth0/128"))):
            with self.subTest(extra=extra), self.assertRaises(ImproperlyConfigured):
                loader(**extra)
        values = loader(DJANGO_TRUST_PROXY_CLIENT_IP="true", DJANGO_TRUSTED_PROXY_CIDRS="10.0.0.0/8,2001:db8:1::/48")
        self.assertTrue(values["TRUST_PROXY_CLIENT_IP"])

    @override_settings(TRUST_PROXY_CLIENT_IP=True, TRUSTED_PROXY_CIDRS=("10.0.0.0/8", "2001:db8:1::/48"))
    def test_chain_walk_ignores_forged_prefix_and_stops_at_nearest_untrusted_hop(self):
        self.assertEqual(client_ip(self.request("10.0.0.1", "203.0.113.99,198.51.100.1,10.0.0.2")), "198.51.100.1")
        self.assertEqual(client_ip(self.request("10.0.0.1", "203.0.113.99,192.0.2.50")), "192.0.2.50")
        self.assertEqual(client_ip(self.request("2001:db8:1::1", "2001:0db8:2::1,2001:db8:1::2")), "2001:db8:2::1")
        self.assertEqual(client_ip(self.request("::ffff:10.0.0.1", "::ffff:192.0.2.1")), "192.0.2.1")

    @override_settings(TRUST_PROXY_CLIENT_IP=True, TRUSTED_PROXY_CIDRS=("10.0.0.0/8",))
    def test_untrusted_peer_cannot_supply_authoritative_headers(self):
        self.assertEqual(client_ip(self.request("192.0.2.1", "not even an IP")), "192.0.2.1")

    @override_settings(TRUST_PROXY_CLIENT_IP=True, TRUSTED_PROXY_CIDRS=("10.0.0.0/8",))
    def test_trusted_peer_with_invalid_or_unattributable_chain_is_denied(self):
        for header in ("", "unknown", "198.51.100.1,", "198.51.100.1:80", "[2001:db8::1]",
                       "fe80::1%eth0", "10.0.0.2,10.0.0.3", ",".join(["192.0.2.1"] * 21), "x" * 2049):
            with self.subTest(header=header):
                self.assertIsNone(client_ip(self.request("10.0.0.1", header)))
        request = self.request("10.0.0.1", "")
        request.META.pop("HTTP_X_FORWARDED_FOR")
        request.META["HTTP_X_REAL_IP"] = "198.51.100.1"
        self.assertIsNone(client_ip(request))


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   TRUST_PROXY_CLIENT_IP=True, TRUSTED_PROXY_CIDRS=("10.0.0.0/8",))
class ProxyThrottleTests(TestCase):
    def request(self, ip):
        return RequestFactory().post("/login/", REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR=ip)

    def test_clients_behind_one_proxy_receive_separate_but_enforced_ip_budgets(self):
        self.assertTrue(request_allowed(self.request("192.0.2.1"), "login", "first", ip_limit=1))
        self.assertTrue(request_allowed(self.request("192.0.2.2"), "login", "second", ip_limit=1))
        self.assertFalse(request_allowed(self.request("203.0.113.99,192.0.2.1"), "login", "new", ip_limit=1))
        self.assertEqual(EmailRateLimit.objects.get(key=digest("192.0.2.1", "login.ip")).count, 1)
        self.assertEqual(EmailRateLimit.objects.count(), 4)

    def test_account_budget_survives_client_ip_changes(self):
        self.assertTrue(request_allowed(self.request("192.0.2.1"), "login", "same", email_limit=1))
        self.assertFalse(request_allowed(self.request("192.0.2.2"), "login", "same", email_limit=1))

    def test_invalid_chains_do_not_create_persistent_buckets(self):
        self.assertFalse(request_allowed(self.request("bad"), "login", "same"))
        self.assertEqual(EmailRateLimit.objects.count(), 0)

    def test_member_and_admin_login_share_real_attribution_and_protection(self):
        user = get_user_model().objects.create_user("proxy_fixture", password="Disposable-Proxy-926!", is_staff=True)
        for index in range(30):
            self.assertTrue(request_allowed(self.request("192.0.2.1"), "login", str(index), ip_limit=30, email_limit=10))
        for path in ("/login/", "/admin/login/"):
            client = Client()
            data = {"username": user.username, "password": "Disposable-Proxy-926!"}
            blocked = client.post(path, data, REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="203.0.113.99,192.0.2.1")
            self.assertEqual(blocked.status_code, 200)
            self.assertNotIn(SESSION_KEY, client.session)
            self.assertEqual(blocked.context["form"].non_field_errors().as_data()[0].code, "invalid_login")
            success = client.post(path, data, REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="192.0.2.2")
            self.assertEqual(success.status_code, 302)
            self.assertEqual(int(client.session[SESSION_KEY]), user.pk)
