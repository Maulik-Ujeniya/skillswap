from django.contrib import admin, messages
from django.db import transaction
from django.urls import reverse
from django.utils.html import format_html_join


class ReadOnlyAdmin(admin.ModelAdmin):
    actions = None
    list_per_page = 50
    ordering = ("-pk",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ModerationAdmin(ReadOnlyAdmin):
    actions = ("hide_selected", "restore_selected")

    def has_moderate_permission(self, request):
        opts = self.model._meta
        return self.has_view_permission(request) and request.user.has_perm(f"{opts.app_label}.change_{opts.model_name}")

    def _set_hidden(self, request, queryset, hidden):
        from django.core.exceptions import PermissionDenied
        if not self.has_moderate_permission(request):
            raise PermissionDenied
        count = 0
        with transaction.atomic():
            for obj in queryset.select_for_update().order_by("pk"):
                if obj.is_hidden != hidden:
                    queryset.filter(pk=obj.pk).update(is_hidden=hidden)
                    self.log_change(request, obj, "Hidden by moderation." if hidden else "Restored by moderation.")
                    count += 1
        self.message_user(request, f"{count} record(s) {'hidden' if hidden else 'restored'}.", messages.SUCCESS)

    @admin.action(description="Hide selected records", permissions=["moderate"])
    def hide_selected(self, request, queryset):
        self._set_hidden(request, queryset, True)

    @admin.action(description="Restore selected records", permissions=["moderate"])
    def restore_selected(self, request, queryset):
        self._set_hidden(request, queryset, False)


def user_related_links(request, user):
    """Link to related admin lists only where the administrator may view them."""
    links = []
    for label, model_name, field in [
        ("Skills", "skills.SkillListing", "owner"),
        ("Sent barters", "barters.BarterRequest", "sender"),
        ("Received barters", "barters.BarterRequest", "recipient"),
        ("Received reviews", "reviews.Review", "recipient"),
        ("Written reviews", "reviews.Review", "reviewer"),
        ("Wallet", "credits.Wallet", "user"),
    ]:
        from django.apps import apps
        model = apps.get_model(model_name)
        model_admin = admin.site._registry.get(model)
        if model_admin and model_admin.has_view_permission(request):
            url = reverse(f"admin:{model._meta.app_label}_{model._meta.model_name}_changelist")
            links.append((f"{url}?{field}__id__exact={user.pk}", label))
    return format_html_join(" | ", '<a href="{}">{}</a>', links) if links else "No related model permissions."
