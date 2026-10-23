from django.contrib import admin
from core.admin_tools import ReadOnlyAdmin
from .models import Wallet, CreditTransaction


@admin.register(Wallet)
class WalletAdmin(ReadOnlyAdmin):
    list_display = ("user", "balance")
    list_filter = ("user__is_active",)
    search_fields = ("user__username", "user__email")
    list_select_related = ("user",)
    readonly_fields = ("user", "balance")


@admin.register(CreditTransaction)
class CreditTransactionAdmin(ReadOnlyAdmin):
    list_display = ("id", "owner", "kind", "amount", "session", "created_at")
    list_filter = ("kind", "created_at")
    search_fields = ("wallet__user__username", "wallet__user__email", "description", "=session__id")
    list_select_related = ("wallet__user", "session")
    readonly_fields = ("wallet", "session", "kind", "amount", "description", "created_at")

    @admin.display(description="Owner", ordering="wallet__user__username")
    def owner(self, obj):
        return obj.wallet.user
