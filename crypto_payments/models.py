"""V1 crypto checkout, quarantine, transfer, and sweep records."""
import uuid
from decimal import Decimal
from django.db import models
from django.utils import timezone


def _payment_id():
    return f"PAY-{uuid.uuid4().hex[:12].upper()}"


class CryptoPaymentV1Route(models.Model):
    """Explicit v1 asset/network adapter and treasury destinations."""

    PROTOCOL_CHOICES = [
        ('circle_wallet', 'Circle-managed USDC wallet'),
        ('bitcoin', 'Bitcoin native'),
        ('evm_native', 'EVM native coin'),
        ('erc20', 'ERC-20 token'),
        ('solana_native', 'Solana native coin'),
        ('solana_spl', 'Solana SPL token'),
        ('tron_native', 'TRON native coin'),
        ('trc20', 'TRC-20 token'),
    ]

    asset = models.CharField(max_length=20)
    network = models.CharField(max_length=20)
    protocol = models.CharField(max_length=20, choices=PROTOCOL_CHOICES)
    price_id = models.CharField(max_length=80, help_text='CoinGecko asset ID used to quote this asset')
    token_contract = models.CharField(max_length=128, blank=True, default='')
    token_decimals = models.PositiveSmallIntegerField(default=8)
    chain_id = models.PositiveBigIntegerField(null=True, blank=True)
    is_testnet = models.BooleanField(default=False, db_index=True)
    rpc_url = models.URLField(max_length=500, blank=True, default='')
    explorer_url = models.URLField(max_length=500, blank=True, default='')
    finality_blocks = models.PositiveIntegerField(default=6)
    start_block = models.PositiveBigIntegerField(default=0, help_text='Required scan start block for EVM routes')
    enabled = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['network', 'asset']
        constraints = [
            models.UniqueConstraint(fields=['asset', 'network'], name='uniq_crypto_v1_route_asset_network'),
        ]

    def __str__(self):
        return f"v1 {self.asset}/{self.network} ({self.protocol})"


class CryptoPaymentV1Session(models.Model):
    STATUS_AWAITING = 'awaiting_payment'
    STATUS_DETECTED = 'detected'
    STATUS_PAID = 'paid'
    STATUS_UNDERPAID = 'underpaid'
    STATUS_EXPIRED = 'expired'
    STATUS_QUARANTINE_PENDING = 'quarantine_pending'
    STATUS_QUARANTINED = 'quarantined'
    STATUS_CHOICES = [(s, s.replace('_', ' ').title()) for s in (
        STATUS_AWAITING, STATUS_DETECTED, STATUS_PAID, STATUS_UNDERPAID,
        STATUS_EXPIRED, STATUS_QUARANTINE_PENDING, STATUS_QUARANTINED,
    )]
    CHANNEL_ONLINE = 'online_store'
    CHANNEL_POS = 'pos'
    CHANNEL_CHOICES = [(CHANNEL_ONLINE, 'Online store'), (CHANNEL_POS, 'Point of sale')]

    payment_id = models.CharField(max_length=50, unique=True, default=_payment_id, db_index=True)
    invoice = models.ForeignKey('api.UserInvoices', on_delete=models.CASCADE, related_name='crypto_v1_payments')
    store = models.ForeignKey('api.BusinessDetails', on_delete=models.CASCADE, related_name='crypto_v1_payments')
    merchant = models.ForeignKey('api.UserSecure', on_delete=models.CASCADE, related_name='crypto_v1_payments')
    route = models.ForeignKey(CryptoPaymentV1Route, on_delete=models.PROTECT, related_name='payments')
    checkout_channel = models.CharField(max_length=20, choices=CHANNEL_CHOICES, default=CHANNEL_ONLINE)
    order_currency = models.CharField(max_length=10)
    order_amount = models.DecimalField(max_digits=20, decimal_places=2)
    payment_amount = models.DecimalField(max_digits=38, decimal_places=18)
    received_amount = models.DecimalField(max_digits=38, decimal_places=18, default=Decimal('0'))
    exchange_rate = models.DecimalField(max_digits=24, decimal_places=10)
    rate_timestamp = models.DateTimeField()
    deposit_address = models.CharField(max_length=256, db_index=True)
    derivation_index = models.PositiveIntegerField(null=True, blank=True)
    private_key_encrypted = models.BinaryField(null=True, blank=True, editable=False)
    circle_wallet_id = models.CharField(max_length=80, blank=True, default='', db_index=True)
    circle_wallet_set_id = models.CharField(max_length=80, blank=True, default='')
    provider_cursor = models.CharField(max_length=256, blank=True, default='')
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_AWAITING, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    tx_hash = models.CharField(max_length=128, blank=True, default='')
    block_number = models.PositiveBigIntegerField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    underpayment_email_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['route', 'status', 'expires_at'])]

    def __str__(self):
        return f"{self.payment_id} {self.route.asset}/{self.route.network} [{self.status}]"


class CryptoPaymentV1Quarantine(models.Model):
    """Encrypted custody record for a v1 deposit wallet after its quote expires."""

    REASON_EXPIRED_UNPAID = 'expired_unpaid'
    REASON_EXPIRED_UNDERPAID = 'expired_underpaid'
    REASON_LATE_PAYMENT = 'late_payment'
    REASON_CANCELLED = 'cancelled_for_network_change'
    REASON_CHOICES = [
        (REASON_EXPIRED_UNPAID, 'Expired without payment'),
        (REASON_EXPIRED_UNDERPAID, 'Expired underpaid'),
        (REASON_LATE_PAYMENT, 'Payment verified after expiry'),
        (REASON_CANCELLED, 'Cancelled for network change'),
    ]

    payment = models.OneToOneField(
        CryptoPaymentV1Session, on_delete=models.PROTECT, related_name='quarantine_record',
    )
    public_key = models.CharField(max_length=256, db_index=True)
    private_key = models.BinaryField(null=True, blank=True, help_text='Fernet-encrypted private key; never store plaintext.')
    circle_wallet_id = models.CharField(max_length=80, blank=True, default='')
    circle_wallet_set_id = models.CharField(max_length=80, blank=True, default='')
    derivation_index = models.PositiveIntegerField(null=True, blank=True)
    payment_amount = models.DecimalField(max_digits=38, decimal_places=18)
    received_amount = models.DecimalField(max_digits=38, decimal_places=18, default=Decimal('0'))
    tvl_amount = models.DecimalField(max_digits=20, decimal_places=2)
    tvl_currency = models.CharField(max_length=10)
    exchange_rate = models.DecimalField(max_digits=24, decimal_places=10)
    rate_timestamp = models.DateTimeField()
    reason = models.CharField(max_length=32, choices=REASON_CHOICES)
    expires_at = models.DateTimeField()
    quarantined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-quarantined_at']

    def __str__(self):
        return f"{self.payment.payment_id} [{self.reason}]"


class CryptoPaymentV1Transfer(models.Model):
    """Idempotent finalized source-chain payment observed by a v1 adapter."""

    route = models.ForeignKey(CryptoPaymentV1Route, on_delete=models.PROTECT, related_name='transfers')
    payment = models.ForeignKey(CryptoPaymentV1Session, on_delete=models.SET_NULL, null=True, blank=True, related_name='transfers')
    tx_hash = models.CharField(max_length=128)
    event_index = models.PositiveIntegerField(default=0)
    block_number = models.PositiveBigIntegerField()
    from_address = models.CharField(max_length=256, blank=True, default='')
    to_address = models.CharField(max_length=256)
    amount_raw = models.CharField(max_length=100)
    amount = models.DecimalField(max_digits=38, decimal_places=18)
    circle_token_id = models.CharField(max_length=80, blank=True, default='')
    is_late_payment = models.BooleanField(default=False)
    processed = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-block_number', '-event_index']
        constraints = [
            models.UniqueConstraint(fields=['route', 'tx_hash', 'event_index'], name='uniq_crypto_v1_transfer_event'),
        ]


class CryptoPaymentV1Sweep(models.Model):
    """Audited treasury sweep request; legacy quarantine rows remain read-only history."""

    DEST_TREASURY = 'treasury'
    DEST_QUARANTINE = 'quarantine'
    DEST_CHOICES = [(DEST_TREASURY, 'Treasury'), (DEST_QUARANTINE, 'Legacy quarantine')]
    STATUS_QUEUED = 'queued'
    STATUS_SUBMITTING = 'submitting'
    STATUS_SUBMITTED = 'submitted'
    STATUS_COMPLETED = 'completed'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [(s, s.title()) for s in (STATUS_QUEUED, STATUS_SUBMITTING, STATUS_SUBMITTED, STATUS_COMPLETED, STATUS_FAILED)]

    transfer = models.OneToOneField(CryptoPaymentV1Transfer, on_delete=models.PROTECT, related_name='sweep')
    destination_type = models.CharField(max_length=16, choices=DEST_CHOICES)
    destination_address = models.CharField(max_length=256)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_QUEUED, db_index=True)
    transaction_hash = models.CharField(max_length=128, blank=True, default='')
    provider_transaction_id = models.CharField(max_length=128, blank=True, default='')
    operation_stage = models.CharField(max_length=32, blank=True, default='')
    signed_transaction_encrypted = models.BinaryField(null=True, blank=True, editable=False)
    last_error = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)


class CryptoPaymentV1IndexerState(models.Model):
    route = models.OneToOneField(CryptoPaymentV1Route, on_delete=models.CASCADE, related_name='indexer_state')
    cursor = models.CharField(max_length=256, blank=True, default='')
    last_scanned_block = models.PositiveBigIntegerField(default=0)
    next_derivation_index = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)


class CryptoPaymentV1AddressCounter(models.Model):
    """Global non-reuse counter for every v1 HD-derived deposit address."""
    scope = models.CharField(max_length=32, unique=True, default='global')
    next_index = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)
