from django.contrib import admin

from .models import SkillListing


@admin.register(SkillListing)
class SkillListingAdmin(admin.ModelAdmin):
    list_display = ("title", "owner", "category", "proficiency_level", "availability_status", "created_at")
    list_filter = ("category", "proficiency_level", "availability_status")
    readonly_fields = ("created_at", "updated_at")
    exclude = ("owner",)

    def get_queryset(self, request):
        # Apply the same ownership boundary to admin object and bulk actions.
        return super().get_queryset(request).filter(owner=request.user)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.owner = request.user
        super().save_model(request, obj, form, change)
