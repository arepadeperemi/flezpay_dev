# FlezPay

FlezPay is a business platform for merchants and vendors. It combines online storefronts, in-store POS, inventory, orders, payments, and business operations.

## Stablecoin checkout architecture

FlezPay currently operates **V1**, a multi-asset checkout with transient deposit-wallet custody, source-chain verification, route-specific sweeps, and manual end-of-day trading before merchant withdrawal settlement. **V2 is a proposed future architecture.** Its design and integration requirements are documented below.

### V1 — current checkout and settlement flow

V1 serves online-store checkout and walk-in payments at FlezPay POS. The customer chooses an enabled asset and network; FlezPay creates a unique, expiring payment session and records a locked fiat quote (TVL) before presenting the deposit details.

#### Payment lifecycle

1. **Create an invoice.** The online store or POS creates an invoice in the merchant's fiat currency. The crypto payment session is linked to that invoice.
2. **Choose an asset and network.** The customer selects from enabled asset/network pairs. `CryptoAssets` and `CryptoAssetChains` supply the catalogue; `CryptoPaymentV1Route` controls protocol and operational readiness. Route RPC, contract, decimals, finality, and explorer values are loaded from environment configuration.
3. **Lock the quote and create the deposit wallet.** The quote service obtains the selected asset's current fiat rate and stores the rate, timestamp, invoice amount/currency, expected token amount, and expiry in the v1 session. This fiat amount is the **TVL (transaction value locked)**: market movement after quote creation does not reduce the fiat value recorded for the merchant. Circle Wallets API creates per-checkout USDC deposit wallets. Other supported assets use v1 chain-specific HD derivation.
4. **Verify the payment.** Celery scanners verify transfers on their source chains. Circle's transaction API is used for Circle-managed USDC wallets; chain-specific scanners verify Bitcoin, configured EVM routes, Solana, and TRON. The route's asset, destination, amount, and finality rules must pass before the invoice is completed. A full verified payment creates a pending merchant ledger credit. A sweep must also reconcile successfully before that credit is released from pending to completed.
5. **Handle underpayment.** An online-store underpayment is recorded against the original quote. FlezPay emails the checkout email once with a signed, time-limited continuation link. The link returns to the same store checkout page, reopens the original session and deposit address, and displays the live remaining amount. More verified deposits reduce the balance due; the original quote remains fixed. The session stays available for its configured grace period, then expires and is quarantined if still unpaid. POS underpayments do not send email.
6. **Expire and quarantine.** When an unpaid or underpaid session expires, its public address, encrypted private key or Circle wallet references, derivation data when applicable, TVL, quote rate, received amount, and expiry are recorded in `CryptoPaymentV1Quarantine`. Expiry does not send funds to a quarantine address. Late verified deposits are attached to the quarantine record and are not treated as a new merchant sale. Circle retains control of private keys for Circle-created USDC wallets.
7. **Sweep deposits to the off-ramp destination.** Each enabled v1 route must have a matching active `CryptoLedgerSweepWallet`. These destination addresses are currently Binance wallets. The sweep worker locally signs non-Circle transactions for Bitcoin native SegWit, EVM native/ERC-20, Solana native/SPL, and TRON native/TRC-20 routes. Circle-managed USDC sweeps use Circle's transfer API. A non-Circle signed transaction is encrypted and persisted before broadcast; retries rebroadcast the same signed transaction. The system verifies the destination transfer and finality before completing the sweep and releasing the pending merchant credit.
8. **Trade and fund settlement liquidity.** FlezPay operations consolidate and manually trade swept funds on Binance, typically at end of business day, then transfer payout liquidity to the Paystack wallet. Operators reconcile sweep, trade, and transfer records across the FlezPay, Binance, and Paystack operational surfaces.
9. **Pay merchant withdrawals.** Verified sales appear in the merchant's FlezPay balance. On the store owner's withdrawal request, Paystack settles to the merchant. The store-owning merchant bears the disbursement fee.

#### Transient custody and risk mitigation

During V1, deposits are held in route-specific wallets until their sweeps reach the configured off-ramp destination. For non-USDC routes, FlezPay controls the generated wallet keys and therefore has temporary custody and transaction-signing responsibility. For USDC routes, Circle manages the wallet keys, while FlezPay stores Circle wallet references and public payment details. After a successful sweep, the assets are held at the configured off-ramp destination; FlezPay then manages the manual trade and Paystack funding stages.

This flow carries private-key compromise, fee-payer compromise, mistaken destination, delayed or failed sweep, chain congestion, price movement, trading, liquidity, and operational reconciliation risks. The controls in the implementation and operating process are: unique expiring payment wallets; a locked fiat quote and immutable session evidence; encrypted v1 seed configuration and encrypted per-session keys at rest; no private-key exposure to checkout or admin screens; internal quarantine on expiry; explicit route readiness and sweep-wallet checks; separate fee-payer keys for token sweeps; encrypted signed transactions saved before broadcast; idempotent rebroadcast; destination and finality verification; pending merchant credits until the required sweep completes; and reconciliation of on-chain, Binance, FlezPay-ledger, and Paystack records. Operators should restrict access to `ENC_KEY`, the encrypted `CRYPTO_PAYMENT_V1_HD_WALLET_SEED`, RPC/API credentials, and funded fee-payer keys, and keep production secrets out of source control and logs. These controls reduce exposure; they do not remove the custody and trading risks borne by FlezPay.

| Cost or risk | Responsibility in V1 |
| --- | --- |
| Deposit-wallet sweep fees and any fee-buffer shortfall | FlezPay calculates and discloses the fee in the checkout amount; FlezPay bears overruns or shortfalls. |
| Price movement, spread, slippage, and liquidity during manual trading | FlezPay. The locked TVL protects the merchant's fiat sale value, not FlezPay's trading margin. |
| Transfer of payout liquidity to Paystack | FlezPay accounts for the transfer and provider costs. |
| Paystack merchant disbursement fee | The store-owning FlezPay merchant. |

The rate snapshot, locked TVL, quoted token amount, sweep fee/buffer, received amount, sweep transaction, trade result, Paystack funding, and merchant payout should remain independently reconcilable.

#### V1 routes, operations, and code

The online-store API is under `/api/v1/store/checkout/crypto/`; the route catalogue is `/api/v1/crypto-payments/routes/`; POS uses `/api/v1/pos/checkout/crypto/create/`. Routes are database records keyed by asset and network. A route is offered only when it matches the asset/network catalogue, is enabled, passes protocol and environment validation, and has an active matching sweep wallet. USDC uses Circle-managed deposit wallets and Circle transaction verification on MATIC, ARB, AVAX, BASE, and SOL mainnet, and MATIC-AMOY, ARB-SEPOLIA, AVAX-FUJI, BASE-SEPOLIA, and SOL-DEVNET testnet. Other supported assets use their configured Bitcoin, EVM, Solana, or TRON protocol adapters.

Non-Circle v1 payment keys derive from the encrypted `CRYPTO_PAYMENT_V1_HD_WALLET_SEED`. ERC-20, SPL, and TRC-20 sweeps require a separate funded gas/fee payer; TRON routes also require sufficient configured TRX funding and fee limits. Route readiness rejects token sweep routes without valid fee-payer configuration. The route seed command is `python manage.py seed_crypto_v1_testnet`; generated routes remain disabled until configured and validated.

The Celery Beat tasks scan v1 source chains, expire and quarantine sessions, submit sweeps, and reconcile sweep finality. The `setup_periodic_tasks` command synchronizes configured schedules and removes retired v2 scanner schedule rows.

### V2 — proposed Circle and NEAR Intents architecture

V2 proposes consolidating supported customer assets into **USDC on a static Stellar custody wallet operated by Mercuryo**, a Stellar anchor, for subsequent off-ramp and merchant settlement. The following describes the intended integration boundary and flow.

#### Proposed asset routing

| Customer asset and source network | Proposed wallet/deposit method | Proposed conversion and destination |
| --- | --- | --- |
| USDC on a Circle Wallets/CCTP-supported source chain | Create a unique per-checkout deposit wallet through Circle Wallets API and verify the incoming transfer through Circle | Circle CCTP burns source USDC, waits for attestation, and mints/delivers USDC to the Mercuryo-operated Stellar USDC custody wallet. |
| USDC on a network outside the enabled Circle CCTP set | Enable only if a supported NEAR Intents route exists for that exact asset/network | NEAR Intents deposit/quote/swap flow to the same Stellar USDC custody destination; otherwise keep the route disabled. |
| USDT and other supported assets on EVM-compatible networks, TON, Bitcoin, and other explicitly enabled protocols | Integrate NEAR Intents to create the per-checkout deposit wallet/intent and quote for that exact source asset/network | NEAR Intents swaps the deposit to USDC and delivers it to the same Mercuryo-operated Stellar USDC custody wallet. |

The customer would still select an asset and network at checkout. V2 would create a unique expiring payment intent and lock the fiat TVL, verify the source deposit, then execute the chosen route. USDC on supported Circle chains uses CCTP. For USDT and other supported assets, the planned NEAR Intents integration creates the source deposit intent/wallet and quote; the deposit is then swapped to USDC and sent to Stellar. NEAR Intents is used only when its current catalog and quote support the exact source and Stellar-USDC destination. This proposal does not mean every EVM chain, TON asset, or Bitcoin route is automatically supported; enablement must follow provider availability and explicit route configuration.

#### Proposed custody and risk controls

Circle Wallets would hold the keys for Circle-created USDC deposit wallets, while Circle CCTP handles the cross-chain USDC transfer. NEAR Intents would provide the deposit/quote workflow for its supported non-USDC and non-CCTP routes. Before enabling that flow, FlezPay must define how provider-generated deposit addresses, quote identifiers, expiry, source transaction evidence, swap status, refund status, and the destination Stellar transfer are persisted and reconciled. NEAR source signing or custody responsibilities must be confirmed against the selected NEAR Intents integration; do not assume the API removes FlezPay's operational or settlement risk.

The implementation plan must include authenticated and idempotent intent creation, source/destination network separation, quote expiry and refund handling, settlement finality checks, a funded Stellar destination with the correct USDC trustline, strict testnet/mainnet separation, restricted signing authority, secret isolation, audit logs, monitoring, and operator recovery procedures. Merchant fiat credit and withdrawal must remain separate ledger states and use the locked checkout TVL. The Mercuryo Stellar address is a custody/off-ramp destination; it must be configured only after Mercuryo confirms the correct network, account readiness, and receiving asset details.

#### Proposed V2 underpayment, expiry, and wallet safeguards

V2 must bind every payment session to one invoice, merchant, asset, source network, quoted fiat TVL, provider wallet or intent ID, deposit address, quote, and expiry. Track verified deposits against the original expected token amount and use chain finality before updating the received balance. An underpayment must not complete the invoice or release the merchant credit. Notify the customer using a signed, single-purpose, expiring continuation link that returns to the same store checkout and displays the current remaining amount. Keep using the existing provider intent only while its quote and deposit address are still valid. If the provider cannot extend that intent safely, create a fresh intent and reconcile late deposits on the old one separately; never direct a customer to send funds to an expired address.

Expired or failed sessions must stop accepting new payment instructions and retain an auditable record of the public wallet/intent references, locked TVL, quote, received transfers, expiry, and provider status. Quarantine is an internal records and custody state, not a destination wallet. Do not create a merchant credit from an expired, partial, or unverified payment. Handle late deposits through an explicit review, refund, or recovery path, with duplicate transfer and duplicate settlement protection.

Circle-managed USDC private keys remain with Circle. For NEAR Intents, persist only the provider data needed to verify and reconcile the intent; confirm the provider's source-wallet custody and signing model before implementation, and do not assume an intent API removes FlezPay's key-management responsibilities. Keep any FlezPay-controlled signer secrets out of payment records and checkout responses, isolate them from web processes where possible, restrict access, encrypt stored signing material, and log settlement state transitions without logging secrets. Create idempotent settlement jobs only after the source payment is verified; retry the same provider operation safely, reconcile the final Stellar USDC transaction and destination trustline, and release the pending merchant credit only after successful destination finality. These measures reduce replay, key exposure, stale-wallet, and accounting risks while leaving provider, chain, and operational risks subject to explicit controls.

#### General wallet generation is separate

The general crypto wallet API at `api/crypto/` creates longer-lived wallet records. It is separate from V1 per-checkout deposit wallets and from the proposed V2 provider-generated payment intents. The Circle API keys `CIRCLE_USDC_API_KEY` and `CIRCLE_USDC_TESTNET`, plus `HEX_ENCODED_ENTITY_SECRET_KEY`, are used by the active V1 Circle-managed USDC checkout integration.

### Main code locations

| Area | Code |
| --- | --- |
| Supported assets and chains | [`api/crypto/chain_config.py`](api/crypto/chain_config.py) |
| General generated-wallet API | [`api/crypto/views.py`](api/crypto/views.py), [`api/crypto/wallet_generation.py`](api/crypto/wallet_generation.py), [`api/crypto/usdt.py`](api/crypto/usdt.py) |
| V1 online-store and POS checkout API | [`crypto_payments/views.py`](crypto_payments/views.py), [`crypto_payments/urls.py`](crypto_payments/urls.py) |
| V1 sessions, routes, quarantine, verification, and sweeps | [`crypto_payments/models.py`](crypto_payments/models.py), [`crypto_payments/v1_services.py`](crypto_payments/v1_services.py), [`crypto_payments/v1_sweeps.py`](crypto_payments/v1_sweeps.py) |
| V1 scanners, expiry, and sweep tasks | [`crypto_payments/v1_tasks.py`](crypto_payments/v1_tasks.py) |
| Environment template | [`.env.example`](.env.example) |

## Local development

### Requirements

- Python version supported by the pinned packages in `requirements.txt`.
- MySQL and Redis for the Django application, Celery, and WebSocket features.
- Test credentials and RPC endpoints for the integrations being developed.

### Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill required local settings in `.env`, apply migrations, and start Django:

```bash
python manage.py migrate
python manage.py runserver 8000
```

V1 scanning, sweep submission/reconciliation, and expiry handling run through Celery Beat. Enable a route only after its chain ID, RPC URL, token contract, decimals, finality depth, explorer URL, valid sweep destination, required fee-payer key and balance, and operational support are configured. Keep real API keys, entity secrets, mnemonic seeds, and signing keys out of source control and logs. Keep testnet and mainnet credentials and treasury readiness separate.

## Product overview

FlezPay provides online storefronts, in-store POS, inventory, orders, payments, and business tools. Its current stablecoin checkout model gives merchants a fiat-valued pending balance while FlezPay operates the conversion and payout process. Automated CCTP and NEAR Intents settlement is a proposed v2 evolution.

## License

This codebase is distributed for product evaluation, architectural review, and partner integration testing. All rights reserved by FlezPay.
