"""
Django admin for stablecoin checkout and settlement models.
"""
from django.contrib import admin

from crypto_payments.models import (
    CryptoPaymentV1Quarantine, CryptoPaymentV1Route, CryptoPaymentV1Session, CryptoPaymentV1Transfer,
    CryptoPaymentV1Sweep,
)


@admin.register(CryptoPaymentV1Route)
class CryptoPaymentV1RouteAdmin(admin.ModelAdmin):
    list_display = ['asset', 'network', 'protocol', 'is_testnet', 'enabled', 'finality_blocks', 'updated_at']
    list_filter = ['network', 'protocol', 'is_testnet', 'enabled']
    search_fields = ['asset', 'network', 'token_contract']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(CryptoPaymentV1Session)
class CryptoPaymentV1SessionAdmin(admin.ModelAdmin):
    list_display = ['payment_id', 'asset', 'network', 'status', 'payment_amount', 'received_amount', 'expires_at']
    list_filter = ['route__network', 'route__asset', 'status', 'checkout_channel']
    search_fields = ['payment_id', 'deposit_address', 'invoice__invoice_id']
    readonly_fields = [
        f.name for f in CryptoPaymentV1Session._meta.fields
        if f.name != 'private_key_encrypted'
    ]
    exclude = ['private_key_encrypted']

    @admin.display(description='Asset')
    def asset(self, obj):
        return obj.route.asset

    @admin.display(description='Network')
    def network(self, obj):
        return obj.route.network

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CryptoPaymentV1Quarantine)
class CryptoPaymentV1QuarantineAdmin(admin.ModelAdmin):
    list_display = ['payment', 'asset', 'network', 'reason', 'tvl_amount', 'tvl_currency', 'received_amount', 'quarantined_at']
    list_filter = ['reason', 'payment__route__network', 'payment__route__asset']
    search_fields = ['payment__payment_id', 'public_key']
    readonly_fields = [
        f.name for f in CryptoPaymentV1Quarantine._meta.fields
        if f.name != 'private_key'
    ]
    exclude = ['private_key']

    @admin.display(description='Asset')
    def asset(self, obj):
        return obj.payment.route.asset

    @admin.display(description='Network')
    def network(self, obj):
        return obj.payment.route.network

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CryptoPaymentV1Transfer)
class CryptoPaymentV1TransferAdmin(admin.ModelAdmin):
    list_display = ['route', 'tx_hash', 'event_index', 'block_number', 'amount', 'is_late_payment', 'processed']
    list_filter = ['route__network', 'route__asset', 'is_late_payment', 'processed']
    search_fields = ['tx_hash', 'to_address', 'payment__payment_id']
    readonly_fields = [f.name for f in CryptoPaymentV1Transfer._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CryptoPaymentV1Sweep)
class CryptoPaymentV1SweepAdmin(admin.ModelAdmin):
    list_display = ['transfer', 'destination_type', 'destination_address', 'status', 'transaction_hash', 'updated_at']
    list_filter = ['destination_type', 'status']
    search_fields = ['transfer__tx_hash', 'destination_address', 'transaction_hash']
    readonly_fields = [f.name for f in CryptoPaymentV1Sweep._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
