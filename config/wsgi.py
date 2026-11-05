import os
from django.conf import settings
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
application = get_wsgi_application()

if settings.RENDER_FREE_EDGE_HTTPS:
    django_application = application

    def application(environ, start_response):
        # Render Free redirects public HTTP at the edge and has no private ingress.
        # Platform liveness probes can still reach the process over HTTP.
        if environ.get("PATH_INFO") != "/healthz":
            environ["wsgi.url_scheme"] = "https"
        return django_application(environ, start_response)
