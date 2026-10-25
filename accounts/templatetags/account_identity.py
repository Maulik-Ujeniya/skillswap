from django import template
from accounts.identity import friendly_name

register = template.Library()
register.filter("display_name", friendly_name)
