"""Provider-independent Linux WSGI entry point; no service is launched on import."""
import os

wsgi_app = "config.wsgi:application"
bind = os.environ.get("GUNICORN_BIND", "127.0.0.1:8000")
workers = 2
worker_class = "sync"
timeout = 60
accesslog = "-"
errorlog = "-"
# OAuth codes and password-reset tokens can occur in URLs: omit URL, query,
# headers and client identifiers rather than relying on ad-hoc redaction.
access_log_format = "method=%(m)s status=%(s)s duration=%(L)s"
# Django's explicit proxy opt-in is the only forwarded-scheme mechanism.
secure_scheme_headers = {}
forwarded_allow_ips = ""
