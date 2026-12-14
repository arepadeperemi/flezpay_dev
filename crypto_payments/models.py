"""Stablecoin checkout records and idempotent cross-chain settlement records."""
import uuid
from decimal import Decimal
from django.db import models
from django.utils import timezone


def _payment_id():
    return f"PAY-{uuid.uuid4().hex[:12].upper()}"


class CryptoPaymentSession(models.Model):
    STATUS_CREATED = 'created'
    STATUS_AWAITING = 'awaiting_payment'
    STATUS_DETECTED = 'detected'
    STATUS_PAID = 'paid'
    STATUS_UNDERPAID = 'underpaid'
    STATUS_OVERPAID = 'overpaid'
    STATUS_EXPIRED = 'expired'
    STATUS_CANCELLED = 'cancelled'
    STATUS_FAILED = 'failed'

    STATUS_CHOICES = [
        (STATUS_CREATED, 'Created'),
        (STATUS_AWAITING, 'Awaiting Payment'),
        (STATUS_DETECTED, 'Detected'),
        (STATUS_PAID, 'Paid'),
        (STATUS_UNDERPAID, 'Underpaid'),
        (STATUS_OVERPAID, 'Overpaid'),
        (STATUS_EXPIRED, 'Expired'),
        (STATUS_CANCELLED, 'Cancelled'),
        (STATUS_FAILED, 'Failed'),
    ]

    # Identifiers
    payment_id = models.CharField(
        max_length=50, unique=True, default=_payment_id,
        db_index=True, help_text="Human-readable payment ID (PAY-xxxxx)"
    )
    invoice = models.ForeignKey(
        'api.UserInvoices', on_delete=models.CASCADE,
        related_name='crypto_payments', null=True, blank=True
    )
    store = models.ForeignKey(
        'api.BusinessDetails', on_delete=models.CASCADE,
        related_name='crypto_payments'
    )
    merchant = models.ForeignKey(
        'api.UserSecure', on_delete=models.CASCADE,
        related_name='crypto_payments'
    )

    CHANNEL_ONLINE = 'online_store'
    CHANNEL_POS = 'pos'
    CHANNEL_CHOICES = [(CHANNEL_ONLINE, 'Online store'), (CHANNEL_POS, 'Point of sale')]
    checkout_channel = models.CharField(max_length=20, choices=CHANNEL_CHOICES, default=CHANNEL_ONLINE)
    settlement_route = models.CharField(max_length=24, blank=True, default='')

    # Network
    network = models.CharField(max_length=50, default='')
    chain_id = models.BigIntegerField(default=5042002, null=True, blank=True)
    token = models.CharField(max_length=20, default='USDC')
    token_contract = models.CharField(max_length=128, blank=True)
    token_decimals = models.PositiveSmallIntegerField(default=6)

    # Amounts — always use Decimal for money
    order_currency = models.CharField(max_length=10, default='NGN')
    order_amount = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    payment_currency = models.CharField(max_length=10, default='USDC')
    payment_amount = models.DecimalField(
        max_digits=38, decimal_places=18, default=0,
        help_text="Expected token amount (locked at session creation)"
    )
    estimated_sweep_fee = models.DecimalField(
        max_digits=38, decimal_places=18, default=0,
        help_text="Estimated sweep fee, denominated in the payment token"
    )
    fee_buffer = models.DecimalField(
        max_digits=38, decimal_places=18, default=0,
        help_text="Safety buffer added to the sweep fee"
    )
    total_payment_amount = models.DecimalField(
        max_digits=38, decimal_places=18, default=0,
        help_text="payment_amount + estimated_sweep_fee + fee_buffer"
    )
    exchange_rate = models.DecimalField(
        max_digits=20, decimal_places=6, null=True, blank=True,
        help_text="Fiat units per stablecoin unit at session creation"
    )
    rate_timestamp = models.DateTimeField(null=True, blank=True)
    received_amount = models.DecimalField(
        max_digits=38, decimal_places=18, default=Decimal('0'),
        help_text="Total payment token received so far"
    )

    # Wallet
    deposit_address = models.CharField(
        max_length=128, db_index=True,
        help_text="Unique deposit address for this payment"
    )
    derivation_index = models.PositiveIntegerField(null=True, blank=True,
        help_text="BIP-44 derivation index used to generate deposit_address"
    )
    wallet_identifier = models.CharField(
        max_length=100, default='arc-hd-wallet',
        help_text="Wallet account identifier"
    )

    # Status
    status = models.CharField(
        max_length=30, choices=STATUS_CHOICES, default=STATUS_CREATED,
        db_index=True
    )
    is_overpaid = models.BooleanField(default=False)

    # Blockchain confirmation
    tx_hash = models.CharField(max_length=128, null=True, blank=True)
    block_number = models.BigIntegerField(null=True, blank=True)
    log_index = models.IntegerField(null=True, blank=True)

    # Timestamps
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    detected_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Crypto Payment Session'
        verbose_name_plural = 'Crypto Payment Sessions'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['deposit_address', 'status']),
            models.Index(fields=['invoice', 'status']),
        ]

    def __str__(self):
        return f"{self.payment_id} [{self.status}] {self.payment_amount} {self.token}"

    @property
    def is_active(self):
        """
        A session is still active if it can still receive a payment.
        Includes AWAITING, DETECTED, UNDERPAID states.
        Excludes PAID, CANCELLED, FAILED, EXPIRED.
        """
        active_statuses = (
            self.STATUS_CREATED,
            self.STATUS_AWAITING,
            self.STATUS_DETECTED,
            self.STATUS_UNDERPAID,
        )
        return (
            self.status in active_statuses
            and timezone.now() < self.expires_at
        )

    @property
    def is_expired(self):
        return timezone.now() >= self.expires_at


class CryptoPaymentTransfer(models.Model):
    """
    Immutable record of an on-chain ERC-20 Transfer event.
    Never deleted — permanent financial audit trail.
    """
    chain_id = models.BigIntegerField(default=5042002, null=True, blank=True)
    network = models.CharField(max_length=50, default='')
    tx_hash = models.CharField(max_length=128, db_index=True)
    log_index = models.IntegerField()
    block_number = models.BigIntegerField(db_index=True)
    from_address = models.CharField(max_length=128, db_index=True)
    to_address = models.CharField(max_length=128, db_index=True)
    amount_raw = models.CharField(max_length=100, help_text="Raw integer token amount")
    amount = models.DecimalField(
        max_digits=38, decimal_places=18,
        help_text="Token amount calculated using the configured token decimals"
    )

    # Payment session (null if address not matched to any active session)
    payment = models.ForeignKey(
        CryptoPaymentSession, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='transfers'
    )

    # Processing state
    processed = models.BooleanField(default=False)
    is_late_payment = models.BooleanField(
        default=False,
        help_text="True if transfer arrived after session expiry"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Crypto Payment Transfer'
        verbose_name_plural = 'Crypto Payment Transfers'
        ordering = ['-block_number', '-log_index']
        # Core idempotency constraint — prevents duplicate processing
        unique_together = [['chain_id', 'tx_hash', 'log_index']]
        indexes = [
            models.Index(fields=['to_address', 'processed']),
            models.Index(fields=['payment', 'processed']),
        ]

    def __str__(self):
        return f"Transfer {self.tx_hash[:12]}... → {self.to_address[:10]}... ({self.amount})"


class CryptoPaymentIndexerState(models.Model):
    """
    Finalized block cursor for EVM transfer scanning, one row per network.
    """
    network = models.CharField(max_length=50, unique=True)
    last_processed_block = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Crypto Payment Indexer State'

    def __str__(self):
        return f"{self.network}: block {self.last_processed_block}"


class CryptoWalletTransfer(models.Model):
    """A finalized inbound token transfer to a user-generated deposit wallet."""

    wallet = models.ForeignKey(
        'api.CryptoLedger', on_delete=models.CASCADE, related_name='verified_transfers'
    )
    asset = models.CharField(max_length=12)
    network = models.CharField(max_length=32)
    transaction_hash = models.CharField(max_length=128)
    event_index = models.PositiveIntegerField(default=0)
    amount = models.DecimalField(max_digits=30, decimal_places=10)
    amount_raw = models.CharField(max_length=100, blank=True)
    provider_transaction_id = models.CharField(max_length=80, blank=True)
    block_number = models.PositiveBigIntegerField(null=True, blank=True)
    verified_at = models.DateTimeField()
    processed = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['network', 'asset', 'transaction_hash', 'event_index'],
                name='uniq_wallet_asset_deposit_tx',
            )
        ]

    def __str__(self):
        return f"{self.asset} {self.amount} on {self.network}: {self.transaction_hash[:12]}"


class WalletSettlement(models.Model):
    """Idempotent CCTP or NEAR Intents settlement for a verified wallet transfer."""

    ROUTE_CCTP = 'cctp'
    ROUTE_NEAR_INTENTS = 'near_intents'
    ROUTE_CHOICES = [(ROUTE_CCTP, 'Circle CCTP'), (ROUTE_NEAR_INTENTS, 'NEAR Intents')]
    STATUS_QUEUED = 'queued'
    STATUS_SUBMITTING = 'submitting'
    STATUS_SOURCE_PENDING = 'source_pending'
    STATUS_ATTESTATION_PENDING = 'attestation_pending'
    STATUS_DESTINATION_PENDING = 'destination_pending'
    STATUS_WAITING_DESTINATION = 'waiting_destination'
    STATUS_COMPLETED = 'completed'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [
        (STATUS_QUEUED, 'Queued'), (STATUS_SUBMITTING, 'Submitting'),
        (STATUS_SOURCE_PENDING, 'Source pending'),
        (STATUS_ATTESTATION_PENDING, 'Waiting for Circle attestation'),
        (STATUS_DESTINATION_PENDING, 'Destination pending'),
        (STATUS_WAITING_DESTINATION, 'Waiting for destination setup'),
        (STATUS_COMPLETED, 'Completed'), (STATUS_FAILED, 'Failed'),
    ]

    transfer = models.OneToOneField(
        CryptoWalletTransfer, on_delete=models.CASCADE, related_name='settlement'
    )
    route = models.CharField(max_length=24, choices=ROUTE_CHOICES)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_QUEUED, db_index=True)
    source_transaction_id = models.CharField(max_length=80, blank=True)
    source_transaction_hash = models.CharField(max_length=128, blank=True)
    source_signed_transaction = models.TextField(blank=True)
    destination_transaction_hash = models.CharField(max_length=128, blank=True)
    cctp_message = models.TextField(blank=True)
    cctp_attestation = models.TextField(blank=True)
    near_quote_id = models.CharField(max_length=128, blank=True)
    near_deposit_address = models.CharField(max_length=256, blank=True)
    near_deposit_memo = models.CharField(max_length=256, blank=True)
    near_status = models.CharField(max_length=64, blank=True)
    destination_address = models.CharField(max_length=64)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.route} {self.transfer.transaction_hash[:12]} [{self.status}]"


class CryptoPaymentSettlement(models.Model):
    """Auditable, retryable routing state for a verified checkout payment."""

    ROUTE_CCTP = 'cctp'
    ROUTE_NEAR_INTENTS = 'near_intents'
    ROUTE_CHOICES = [(ROUTE_CCTP, 'Circle CCTP'), (ROUTE_NEAR_INTENTS, 'NEAR Intents')]
    STATUS_QUEUED = 'queued'
    STATUS_WAITING_CONFIG = 'waiting_config'
    STATUS_QUOTED = 'quoted'
    STATUS_SOURCE_PENDING = 'source_pending'
    STATUS_ATTESTATION_PENDING = 'attestation_pending'
    STATUS_DESTINATION_PENDING = 'destination_pending'
    STATUS_COMPLETED = 'completed'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [(value, value.replace('_', ' ').title()) for value in (
        STATUS_QUEUED, STATUS_WAITING_CONFIG, STATUS_QUOTED,
        STATUS_SOURCE_PENDING, STATUS_ATTESTATION_PENDING,
        STATUS_DESTINATION_PENDING, STATUS_COMPLETED, STATUS_FAILED,
    )]

    payment = models.OneToOneField(CryptoPaymentSession, on_delete=models.PROTECT, related_name='settlement')
    route = models.CharField(max_length=24, choices=ROUTE_CHOICES)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_QUEUED, db_index=True)
    destination_address = models.CharField(max_length=128, blank=True)
    source_transaction_hash = models.CharField(max_length=128, blank=True)
    destination_transaction_hash = models.CharField(max_length=128, blank=True)
    provider_reference = models.CharField(max_length=128, blank=True)
    provider_payload = models.JSONField(default=dict, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.payment.payment_id} {self.route} [{self.status}]"


class CryptoPaymentV1Route(models.Model):
    """Explicit v1 asset/network adapter and treasury destinations."""

    PROTOCOL_CHOICES = [
        ('bitcoin', 'Bitcoin native'),
        ('evm_native', 'EVM native coin'),
        ('erc20', 'ERC-20 token'),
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
    derivation_index = models.PositiveIntegerField()
    private_key_encrypted = models.BinaryField(null=True, blank=True, editable=False)
    provider_cursor = models.CharField(max_length=256, blank=True, default='')
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_AWAITING, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    tx_hash = models.CharField(max_length=128, blank=True, default='')
    block_number = models.PositiveBigIntegerField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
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
    private_key = models.BinaryField(help_text='Fernet-encrypted private key; never store plaintext.')
    derivation_index = models.PositiveIntegerField()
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
