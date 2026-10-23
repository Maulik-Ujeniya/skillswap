from django.contrib import admin
from core.admin_tools import ModerationAdmin

from .models import SkillListing


@admin.register(SkillListing)
class SkillListingAdmin(ModerationAdmin):
    list_display = ("title", "owner", "category", "proficiency_level", "availability_status", "is_hidden", "created_at", "updated_at")
    list_filter = ("is_hidden", "category", "proficiency_level", "availability_status", "created_at")
    search_fields = ("title", "description", "owner__username", "owner__email")
    list_select_related = ("owner",)
    readonly_fields = ("owner", "title", "category", "description", "proficiency_level", "availability_status", "is_hidden", "created_at", "updated_at")
