"""Synthetic configuration only; no external DNS, database or credentials used."""
import os
import runpy
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from . import test_deployment, test_production_preflight
from config.database import validate_production_database


class ExternalPostgreSQLTests(SimpleTestCase):
    def load(self, **extra):
        return test_deployment.ProductionSettingsTests().load(**extra)

    def test_every_mandatory_component_is_explicit_and_non_placeholder(self):
        for key in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST"):
            for value in (None, "", "<placeholder>"):
                with self.subTest(key=key, value=value), self.assertRaises(ImproperlyConfigured):
                    self.load(**{key: value})

    def test_dotenv_cannot_supply_missing_production_database_credentials(self):
        env = {"DJANGO_DEBUG": "false", "DJANGO_SECRET_KEY": "synthetic-secret-" * 5,
               "DJANGO_ALLOWED_HOSTS": "app.example.invalid", "DJANGO_PUBLIC_URL": "https://app.example.invalid"}
        def simulated_dotenv(*args, **kwargs):
            os.environ.update(POSTGRES_DB="synthetic", POSTGRES_USER="synthetic",
                              POSTGRES_PASSWORD="synthetic-private", POSTGRES_HOST="db.example.invalid")
        with patch.dict(os.environ, env, clear=True), patch("dotenv.load_dotenv", side_effect=simulated_dotenv):
            with self.assertRaisesMessage(ImproperlyConfigured, "explicitly outside .env"):
                runpy.run_path(str(settings.BASE_DIR / "config/settings.py"))

    def test_local_and_unsafe_hosts_are_rejected_for_all_production_entry_points(self):
        for host in ("localhost", "LOCALHOST.", "x.localhost", "localhost.localdomain", "db.internal",
                     "127.0.0.1", "127.1", "2130706433", "::1", "::ffff:127.0.0.1", "192.168.1.3",
                     "0.0.0.0", "169.254.1.2", "192.0.2.1", "2001:db8::1", "fc00::1", "/tmp",
                     "224.0.0.1", "ff0e::1", "0x7f.0.0.1", "0x7f.0x0.0x0.0x1", "0177.0.0.1",
                     "@socket", "C:\\db", "", "db.example.invalid,localhost", "db.example.invalid,",
                     "https://db.example.invalid", "user:secret@db.example.invalid", "db.example.invalid:5432",
                     "[::1]", "2606:4700::1%scope", "db example.invalid", "db..example.invalid", "db.example.invalid.."):
            with self.subTest(host=host), self.assertRaises(ImproperlyConfigured) as failure:
                self.load(POSTGRES_HOST=host)
            self.assertNotIn("user:secret", str(failure.exception))

    def test_invalid_ports_are_rejected_without_reflecting_input(self):
        for port in ("", "0", "65536", "-1", "１２３", "5432,5433", "password=synthetic-private", "abc"):
            with self.subTest(port=port), self.assertRaises(ImproperlyConfigured) as failure:
                self.load(POSTGRES_PORT=port)
            self.assertNotIn("synthetic-private", str(failure.exception))

    def test_external_components_and_ca_are_preserved_without_network_access(self):
        for host in ("db.example.invalid", "one.example.invalid,two.example.invalid", "8.8.8.8", "2606:4700:4700::1111"):
            with patch("socket.getaddrinfo", side_effect=AssertionError("DNS forbidden")), \
                    patch("psycopg.connect", side_effect=AssertionError("Connection forbidden")):
                db = self.load(POSTGRES_HOST=host, POSTGRES_PORT="6543", POSTGRES_SSLROOTCERT="/trusted/ca.pem")["DATABASES"]["default"]
                self.assertEqual(db["HOST"], host)
                self.assertEqual(db["PORT"], "6543")
                self.assertEqual(db["OPTIONS"], {"sslmode": "verify-full", "gssencmode": "disable",
                                                "sslrootcert": "/trusted/ca.pem", "connect_timeout": 5})

    def test_urls_and_connection_strings_are_not_accepted_as_database_names(self):
        for extra in ({"DATABASE_URL": "postgresql://private:synthetic-private@db.example.invalid/db"},
                      {"POSTGRES_DB": "postgresql://private:synthetic-private@db.example.invalid/db"},
                      {"POSTGRES_DB": "host=localhost password=synthetic-private"}):
            with self.assertRaises(ImproperlyConfigured) as failure:
                self.load(**extra)
            self.assertNotIn("synthetic-private", str(failure.exception))
            self.assertNotIn("private@", str(failure.exception))

    def test_tls_and_ca_guards_never_downgrade_to_connect(self):
        for extra in (*({"POSTGRES_SSLMODE": mode} for mode in ("disable", "allow", "prefer", "require", "verify-ca")),
                      {"POSTGRES_SSLROOTCERT": "relative.pem"}, {"POSTGRES_SSLROOTCERT": "<private-ca>"}):
            with patch("psycopg.connect") as connect, self.assertRaises(ImproperlyConfigured):
                self.load(**extra)
            connect.assert_not_called()

    def test_preflight_rejects_runtime_database_overrides_without_exposing_credentials(self):
        original = self.load()["DATABASES"]["default"]
        fixture = test_production_preflight.ProductionPreflightTests()
        for override in ({"HOST": "localhost"}, {"PORT": "bad-synthetic-private"},
                         {"NAME": "postgresql://synthetic-private@localhost/db"}):
            with fixture.production(DATABASES={"default": {**original, **override}}):
                output = fixture.run_scan(blocked=True)
            self.assertIn("ERROR [database-config]", output)
            self.assertNotIn("synthetic-private", output)

    def test_development_dotenv_local_port_and_connection_options_are_unchanged(self):
        values = self.load(DJANGO_DEBUG="true", POSTGRES_HOST="localhost", POSTGRES_PORT="5433",
                           POSTGRES_SSLROOTCERT="local-ca.pem")
        db = values["DATABASES"]["default"]
        self.assertEqual(db["HOST"], "localhost")
        self.assertEqual(db["PORT"], "5433")
        self.assertEqual(db["OPTIONS"], {"sslmode": "prefer", "connect_timeout": 5, "sslrootcert": "local-ca.pem"})

    def test_validator_rejects_missing_or_wrong_backend_without_credentials_in_errors(self):
        for db in ({}, {"ENGINE": "django.db.backends.sqlite3", "PASSWORD": "synthetic-private"}):
            with self.assertRaises(ValueError) as failure:
                validate_production_database(db)
            self.assertNotIn("synthetic-private", str(failure.exception))
