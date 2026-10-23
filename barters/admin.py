from django.contrib import admin
from core.admin_tools import ReadOnlyAdmin
from .models import BarterRequest, BarterMessage, BarterSession


@admin.register(BarterRequest)
class BarterRequestAdmin(ReadOnlyAdmin):
    list_display = ("id", "sender", "recipient", "requested_skill", "offered_skill", "status", "created_at", "updated_at")
    list_filter = ("status", "created_at")
    search_fields = ("=id", "sender__username", "recipient__username", "requested_skill__title", "offered_skill__title")
    readonly_fields = ("sender", "recipient", "requested_skill", "offered_skill", "message", "status", "created_at", "updated_at")
    list_select_related = ("sender", "recipient", "requested_skill", "offered_skill")


@admin.register(BarterMessage)
class BarterMessageAdmin(ReadOnlyAdmin):
    list_display = ("id", "barter_request", "sender", "created_at")
    list_filter = ("created_at",)
    search_fields = ("=id", "=barter_request__id", "sender__username", "barter_request__recipient__username")
    list_select_related = ("sender", "barter_request")
    readonly_fields = ("barter_request", "sender", "content", "content_access", "created_at")

    def get_fields(self, request, obj=None):
        return ("barter_request", "sender", "content" if request.user.is_superuser else "content_access", "created_at")

    @admin.display(description="Message body")
    def content_access(self, obj):
        return "Message bodies are restricted to superusers for legitimate moderation."

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset if request.user.is_superuser else queryset.defer("content")

    def lookup_allowed(self, lookup, value, request=None):
        # Changelist URL filters must not become a message-body guessing oracle.
        if lookup.split("__", 1)[0] == "content" and (request is None or not request.user.is_superuser):
            return False
        return super().lookup_allowed(lookup, value, request)


@admin.register(BarterSession)
class BarterSessionAdmin(ReadOnlyAdmin):
    list_display = ("id", "barter_request", "proposed_by", "skill_title", "provider", "learner", "duration_hours", "scheduled_for", "status", "settled_at")
    list_filter = ("status", "scheduled_for", "settled_at")
    search_fields = ("=id", "=barter_request__id", "skill_title", "proposed_by__username", "provider__username", "learner__username")
    list_select_related = ("barter_request", "proposed_by", "provider", "learner")
    readonly_fields = ("barter_request", "proposed_by", "delivered_skill", "skill_title", "provider", "learner", "duration_hours", "scheduled_for", "status", "provider_completed_at", "learner_completed_at", "settled_at", "created_at", "updated_at")
