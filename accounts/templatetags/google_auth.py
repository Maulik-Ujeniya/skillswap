from django import template

from accounts.google_auth import google_available

register = template.Library()


@register.simple_tag
def google_auth_available():
    return google_available()
