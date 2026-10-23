from django.contrib import admin
from .models import Review


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ("id", "reviewer", "recipient", "rating", "created_at")
    readonly_fields = ("session", "reviewer", "recipient", "rating", "text", "created_at")
    list_select_related = ("reviewer", "recipient")
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
