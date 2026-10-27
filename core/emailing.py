"""Presentation only: attach escaped HTML without sending or changing recipients."""
from django.conf import settings
from django.template.loader import render_to_string
from django.urls import reverse

from accounts.identity import friendly_name


def attach_email_html(message, template_name, context, *, user=None):
    data = {
        "email_title": message.subject,
        "home_url": settings.PUBLIC_BASE_URL.rstrip("/") + reverse("core:home"),
        "recipient_name": friendly_name(user) if user else "there",
        **context,
    }
    message.attach_alternative(render_to_string(template_name, data), "text/html")
    return message
