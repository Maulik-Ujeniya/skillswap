from django.contrib import admin
from django.db.models import Q

from .models import BarterRequest


@admin.register(BarterRequest)
class BarterRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "sender", "recipient", "requested_skill", "status", "created_at")
    list_filter = ("status",)
    readonly_fields = ("sender", "recipient", "requested_skill", "offered_skill", "message", "status", "created_at", "updated_at")
    actions = None
    list_select_related = ("sender", "recipient", "requested_skill")

    def get_queryset(self, request):
        return super().get_queryset(request).filter(Q(sender=request.user) | Q(recipient=request.user))

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
