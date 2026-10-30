from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin, GroupAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import transaction

from core.admin_tools import user_related_links
from .models import UserProfile
from .profile_forms import ProfileForm
from .forms import AccountChangeForm
from allauth.socialaccount.models import SocialAccount, SocialApp, SocialToken

User = get_user_model()
admin.site.unregister(User)


@admin.register(User)
class AccountAdmin(UserAdmin):
    form = AccountChangeForm
    change_form_template = "admin/accounts/user_change_form.html"
    list_display = ("username", "email", "first_name", "last_name", "is_active", "is_staff", "is_superuser", "date_joined")
    list_filter = ("is_active", "is_staff", "is_superuser", "date_joined")
    search_fields = ("username", "email", "first_name", "last_name")
    list_per_page = 50
    ordering = ("username",)
    readonly_fields = ("last_login", "date_joined")
    # Do not expose password hashes or stored password data in account details.
    fieldsets = (
        ("Account", {"fields": ("username", "first_name", "last_name", "email")}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Dates", {"fields": ("date_joined", "last_login")}),
    )
    actions = ("activate_accounts", "deactivate_accounts")

    def get_list_display(self, request):
        fields = super().get_list_display(request)
        return (*fields, "credit_balance") if request.user.has_perm("credits.view_wallet") else fields

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset.select_related("wallet") if request.user.has_perm("credits.view_wallet") else queryset

    def get_fieldsets(self, request, obj=None):
        fields = super().get_fieldsets(request, obj)
        if obj and request.user.has_perm("credits.view_wallet"):
            return (*fields, ("Time credits (read-only)", {"fields": ("credit_balance",)}))
        return fields

    def get_readonly_fields(self, request, obj=None):
        fields = (*self.readonly_fields, "credit_balance")
        if not request.user.is_superuser:
            fields += ("is_staff", "is_superuser", "groups", "user_permissions")
        return fields

    @admin.display(description="Credit balance", ordering="wallet__balance")
    def credit_balance(self, obj):
        try:
            return obj.wallet.balance
        except User.wallet.RelatedObjectDoesNotExist:
            return "Wallet unavailable"

    def has_change_permission(self, request, obj=None):
        if not super().has_change_permission(request, obj):
            return False
        return bool(request.user.is_superuser or obj is None or (not obj.is_staff and not obj.is_superuser and obj.pk != request.user.pk))

    def has_delete_permission(self, request, obj=None):
        # Deleting a user cascades through their financial and barter history.
        return False

    def save_model(self, request, obj, form, change):
        if not request.user.is_superuser and (obj.is_staff or obj.is_superuser):
            raise PermissionDenied("Only superusers can manage privileged accounts.")
        super().save_model(request, obj, form, change)

    def user_change_password(self, request, id, form_url=""):
        obj = self.get_object(request, id)
        if obj and not self.has_change_permission(request, obj):
            raise PermissionDenied
        return super().user_change_password(request, id, form_url)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        obj = self.get_object(request, object_id)
        context = dict(extra_context or {})
        if obj and self.has_view_permission(request, obj):
            context["account_activity_links"] = user_related_links(request, obj)
        return super().change_view(request, object_id, form_url, context)

    def _activate(self, request, queryset, active):
        if not self.has_change_permission(request):
            raise PermissionDenied
        targets = queryset.exclude(pk=request.user.pk)
        if not request.user.is_superuser:
            targets = targets.filter(is_staff=False, is_superuser=False)
        count = 0
        with transaction.atomic():
            for obj in targets.select_for_update().order_by("pk"):
                if obj.is_active != active:
                    User.objects.filter(pk=obj.pk).update(is_active=active)
                    self.log_change(request, obj, "Account activated." if active else "Account deactivated.")
                    count += 1
        self.message_user(request, f"{count} account(s) {'activated' if active else 'deactivated'}. Your own account and unauthorized targets were skipped.", messages.SUCCESS)

    @admin.action(description="Activate selected accounts", permissions=["change"])
    def activate_accounts(self, request, queryset):
        self._activate(request, queryset, True)

    @admin.action(description="Deactivate selected accounts", permissions=["change"])
    def deactivate_accounts(self, request, queryset):
        self._activate(request, queryset, False)


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    form = ProfileForm
    list_display = ("user", "location", "account_active", "account_staff", "joined")
    list_filter = ("user__is_active", "user__is_staff", "user__date_joined")
    search_fields = ("user__username", "user__email", "location", "skills", "interests")
    list_select_related = ("user",)
    list_per_page = 50
    ordering = ("user__username",)
    readonly_fields = ("user",)
    fields = ("user", "bio", "location", "profile_picture", "skills", "interests")
    actions = None

    @admin.display(boolean=True, ordering="user__is_active")
    def account_active(self, obj):
        return obj.user.is_active

    @admin.display(boolean=True, ordering="user__is_staff")
    def account_staff(self, obj):
        return obj.user.is_staff

    @admin.display(description="Joined", ordering="user__date_joined")
    def joined(self, obj):
        return obj.user.date_joined

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.unregister(Group)


@admin.register(Group)
class PermissionGroupAdmin(GroupAdmin):
    actions = None

    def has_add_permission(self, request):
        return request.user.is_superuser and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_delete_permission(request, obj)


class SocialIdentityOversightAdmin(admin.ModelAdmin):
    """Authentication identities are not editable through administrative forms."""

    actions = None
    list_display = ("user", "provider", "uid", "last_login", "date_joined")
    list_select_related = ("user",)
    search_fields = ("user__username", "uid")
    list_filter = ("provider",)
    fields = ("user", "provider", "uid", "last_login", "date_joined")
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class SocialCredentialOversightAdmin(SocialIdentityOversightAdmin):
    """Do not expose stored credentials or alternate editable identity relations."""

    list_display = ("pk",)
    list_select_related = False
    search_fields = ()
    list_filter = ()
    fields = ("pk",)
    readonly_fields = fields

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_view_permission(request, obj)


admin.site.unregister((SocialAccount, SocialApp, SocialToken))
admin.site.register(SocialAccount, SocialIdentityOversightAdmin)
admin.site.register((SocialApp, SocialToken), SocialCredentialOversightAdmin)
