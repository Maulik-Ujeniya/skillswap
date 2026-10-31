"""Explicit build/start commands for a separately approved Linux deployment."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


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
    parser.add_argument("command", choices=("build", "start"))
    args = parser.parse_args()
    try:
        {"build": build, "start": start}[args.command]()
    except (RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
