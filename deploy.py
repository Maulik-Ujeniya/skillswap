"""Explicit build/start commands for a separately approved Linux deployment."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

from config.database import validate_external_hosts
from config.render import RENDER_ORIGIN_ENV, render_origin_defaults

ROOT = Path(__file__).resolve().parent

# Explicit provider configuration: never inherit a copied development .env.
RENDER_REQUIRED_ENV = (
    "DJANGO_SECRET_KEY", *RENDER_ORIGIN_ENV, "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD",
    "POSTGRES_HOST", "DJANGO_MEDIA_STORAGE_BACKEND", "DJANGO_MEDIA_URL",
    "EMAIL_BACKEND",
    "DEFAULT_FROM_EMAIL", "GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET",
)


def render_environment_check():
    """Offline boundaries only; no credentials or host values in diagnostics."""
    if os.environ.get("DJANGO_DEBUG", "").strip().lower() != "false":
        raise RuntimeError("Render requires explicit production DEBUG configuration.")
    try:
        origin_defaults = render_origin_defaults(os.environ)
    except ValueError as error:
        raise RuntimeError(str(error)) from None
    for name in RENDER_REQUIRED_ENV:
        value = origin_defaults.get(name, os.environ.get(name, "")).strip()
        if not value or value.startswith("<"):
            raise RuntimeError(f"Render requires explicit {name} configuration.")
    mail_inputs = ("BREVO_API_KEY",) if os.environ["EMAIL_BACKEND"] == "core.brevo.EmailBackend" else (
        "EMAIL_HOST", "EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD")
    for name in mail_inputs:
        if not os.environ.get(name, "").strip() or os.environ[name].strip().startswith("<"):
            raise RuntimeError(f"Render requires explicit {name} configuration for the selected mail backend.")
    if os.environ.get("POSTGRES_SSLMODE") != "verify-full":
        raise RuntimeError("Render requires certificate-verified PostgreSQL TLS.")
    try:
        validate_external_hosts(os.environ["POSTGRES_HOST"])
    except ValueError as error:
        raise RuntimeError(str(error)) from None


def render_start():
    render_environment_check()
    production_check()
    from django.conf import settings
    if settings.EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend" and settings.EMAIL_PORT in {25, 465, 587}:
        raise RuntimeError("Render Free blocks the configured SMTP port; approve a compatible mail transport first.")
    # Existing offline checks block unconfigured media/mail/security/static settings.
    # EXTERNAL findings still require operator evidence and owner launch approval.
    subprocess.run([sys.executable, "manage.py", "production_preflight"], cwd=ROOT, check=True)
    start()


def production_check():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    from django.conf import settings
    if settings.DEBUG:
        raise RuntimeError("Deployment commands require DJANGO_DEBUG=false.")
    # Loading settings also validates required secrets, origins and database TLS.


def build():
    if os.environ.get("DJANGO_DEBUG", "").strip().lower() != "false":
        raise RuntimeError("Explicitly set DJANGO_DEBUG=false before deployment build.")
    # These installations occur only when an operator explicitly invokes build.
    for requirement in ("requirements-tooling.txt", "requirements.txt"):
        subprocess.run([sys.executable, "-m", "pip", "install", "-r", requirement],
                       cwd=ROOT, check=True)
    production_check()
    for command in (("check", "--deploy"), ("collectstatic", "--noinput")):
        subprocess.run([sys.executable, "manage.py", *command], cwd=ROOT, check=True)


def start():
    production_check()
    port = os.environ.get("PORT", "")
    if not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise RuntimeError("Set PORT to a valid provider-assigned TCP port.")
    os.chdir(ROOT)
    # Replace this process so the provider's signals reach Gunicorn directly.
    os.execv(sys.executable, [sys.executable, "-m", "gunicorn", "--config",
                            "gunicorn.conf.py", "--bind", f"0.0.0.0:{int(port)}"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "start", "render-start"))
    args = parser.parse_args()
    try:
        {"build": build, "start": start, "render-start": render_start}[args.command]()
    except (RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
