from django.contrib import admin
from core.admin_tools import ModerationAdmin
from .models import Review


@admin.register(Review)
class ReviewAdmin(ModerationAdmin):
    list_display = ("id", "reviewer", "recipient", "rating", "session", "is_hidden", "created_at")
    list_filter = ("is_hidden", "rating", "created_at")
    search_fields = ("reviewer__username", "recipient__username", "text", "=session__id")
    readonly_fields = ("session", "reviewer", "recipient", "rating", "text", "created_at", "is_hidden")
    list_select_related = ("reviewer", "recipient")
