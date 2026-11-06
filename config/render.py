"""Resolve public origin defaults from the Render web service environment."""
import re


RENDER_ORIGIN_ENV = ("DJANGO_PUBLIC_URL", "DJANGO_ALLOWED_HOSTS", "DJANGO_CSRF_TRUSTED_ORIGINS")


def render_origin_defaults(environ):
    if (environ.get("RENDER") != "true" or environ.get("RENDER_SERVICE_TYPE") != "web"
            or environ.get("DJANGO_DEBUG", "").strip().lower() != "false"
            or all(name in environ for name in RENDER_ORIGIN_ENV)):
        return {}

    hostname = environ.get("RENDER_EXTERNAL_HOSTNAME", "")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.onrender\.com", hostname, re.ASCII | re.IGNORECASE):
        raise ValueError("RENDER_EXTERNAL_HOSTNAME must be a bare onrender.com service hostname.")

    hostname = hostname.lower()
    origin = f"https://{hostname}"
    url = environ.get("RENDER_EXTERNAL_URL", "")
    if not url.isascii() or url.lower() not in (origin, origin + "/"):
        raise ValueError("RENDER_EXTERNAL_URL must be the HTTPS origin matching RENDER_EXTERNAL_HOSTNAME.")

    defaults = {
        "DJANGO_PUBLIC_URL": origin,
        "DJANGO_ALLOWED_HOSTS": hostname,
        "DJANGO_CSRF_TRUSTED_ORIGINS": origin,
    }
    return {name: value for name, value in defaults.items() if name not in environ}
