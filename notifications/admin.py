from django.contrib import admin
from core.admin_tools import ReadOnlyAdmin
from .models import Notification


@admin.register(Notification)
class NotificationAdmin(ReadOnlyAdmin):
    list_display = ("id", "recipient", "event_type", "is_read", "created_at", "read_at")
    list_filter = ("event_type", "is_read", "created_at")
    search_fields = ("recipient__username", "recipient__email", "message", "event_key")
    list_select_related = ("recipient", "barter", "session")
    readonly_fields = ("recipient", "event_type", "event_key", "message", "destination", "barter", "session", "is_read", "read_at", "created_at", "updated_at")
