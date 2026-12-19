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

Circle-managed USDC checkout wallets are created through Circle's Wallets API using `CIRCLE_USDC_API_KEY`, `CIRCLE_USDC_TESTNET`, and `HEX_ENCODED_ENTITY_SECRET_KEY`.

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

#### Proposed payment lifecycle

1. **Invoice association.** The online store or FlezPay POS associates each checkout with its merchant, invoice amount, and fiat currency. That invoice identity follows the payment session through deposit verification and settlement.
2. **Asset and source-network selection.** The customer chooses an enabled asset and network from the proposed checkout catalogue. The selected pair maps to a Circle Wallets and CCTP route or to a NEAR Intents deposit and swap route.
3. **Fiat quote and payment destination.** The quote records the exchange rate, expected token amount, fiat TVL, quote time, and expiry. For USDC on networks supported by both Circle Wallets and CCTP, Circle creates a unique wallet for the checkout. For USDT and other configured NEAR Intents routes, NEAR Intents supplies a deposit address or intent and a quote for the selected source network.
4. **Source-payment verification.** Circle transaction records or NEAR Intents deposit status are reconciled with the session. Transfers contribute to the verified received amount only when the asset, source network, destination, amount, and required finality match the session. Duplicate events are idempotent.
5. **Partial, expired, and late payments.** A partial deposit leaves the invoice open and its merchant credit pending. A signed, time-limited continuation link returns the customer to the same store checkout and shows the remaining amount; the original TVL remains associated with the invoice. Later deposits continue against the existing intent while it is valid. An expired intent may be replaced for the remaining amount, with late transfers to the earlier address tracked separately. Expired unpaid or underpaid sessions retain their wallet or intent references, quote, TVL, received transfers, expiry, and provider status in internal quarantine.
6. **Settlement to Stellar USDC.** For a supported cross-chain USDC route, Circle CCTP burns source USDC, obtains an attestation, and mints destination USDC on Stellar. For the configured BSC USDC route and supported USDT or other non-USDC routes, NEAR Intents provides the deposit and swap flow to the same Mercuryo-operated Stellar USDC custody wallet. Each route associates source evidence and provider operation IDs with the Stellar destination transaction and its finality status. Circle's current [supported chains and domains](https://developers.circle.com/cctp/concepts/supported-chains-and-domains) include Stellar; its [Stellar CCTP reference](https://developers.circle.com/cctp/references/stellar) describes Stellar-specific transfer details.
7. **Merchant balance accounting.** Successful source-payment verification creates a pending merchant balance using the locked fiat TVL. The balance becomes available for withdrawal after the corresponding Stellar settlement is confirmed and reconciled. Partial, expired, disputed, or unsettled payments remain incomplete.
8. **Mercuryo off-ramp.** When the store owner requests withdrawal, FlezPay initiates the off-ramp from the static Stellar USDC custody wallet through Mercuryo. Mercuryo performs the conversion and merchant withdrawal using its supported payout methods and requirements. The withdrawal is reconciled against the merchant's available FlezPay balance and the relevant Mercuryo and Stellar transaction records.

#### Proposed asset routing

| Customer asset and source network | Proposed wallet and deposit flow | Proposed settlement outcome |
| --- | --- | --- |
| USDC on a Circle Wallets-supported CCTP source network other than Stellar | A unique checkout wallet is created through Circle Wallets API, with inbound payment verification through Circle | Circle CCTP burns source USDC, waits for attestation, and mints/delivers USDC to the Mercuryo-operated Stellar USDC custody wallet. |
| USDC on the explicitly configured BSC mainnet route | A NEAR Intents deposit and quote are used for that source network | NEAR Intents swaps and settles the deposit as USDC to the same Stellar custody destination. |
| USDT and other supported non-USDC assets on EVM-compatible networks, TRON, Bitcoin, and other supported protocols | NEAR Intents creates the per-checkout deposit wallet/intent and quote for the selected source asset/network | NEAR Intents swaps the deposit to USDC and delivers it to the Mercuryo-operated Stellar USDC custody wallet. |

In this design, the customer selects an asset and network at checkout. V2 associates a unique, expiring payment intent with a locked fiat TVL, verifies the source deposit, and follows the relevant settlement route. USDC on supported Circle source networks follows CCTP; the explicitly configured BSC USDC route follows NEAR Intents. USDT and other supported non-USDC assets use a NEAR Intents source deposit intent and quote before the swap to Stellar USDC. The static Stellar wallet is the settlement destination in this design. Route availability depends on provider support and an executable quote for the exact source and destination; each enabled EVM, TRON, or Bitcoin asset/network pair is configured explicitly.

Settlement environments are selected per route. Circle CCTP uses testnet when the selected source and Stellar destination have compatible testnet deployments; a route without testnet support uses its configured mainnet deployment. The proposed NEAR Intents routes for USDT and BSC USDC use mainnet. Source assets, provider environment, and Stellar destination therefore need an explicit compatible pairing for each route.

#### Proposed custody, risk, and reconciliation model

Circle Wallets retains the private keys for Circle-created USDC deposit wallets, and Circle CCTP performs the cross-chain USDC transfer. NEAR Intents provides the deposit and quote workflow for configured non-CCTP routes, including BSC USDC, and supported non-USDC routes. The selected NEAR integration's source-wallet custody and signing responsibilities are an integration-specific design question. Session records associate provider deposit addresses and intent IDs with the quote, expiry, source transaction evidence, swap status, refund status, and Stellar destination transaction for end-to-end reconciliation.

The proposed architecture separates payment verification, settlement, and merchant withdrawal into auditable states. It includes authenticated, idempotent intent creation; source and destination network identification; quote expiry and refund tracking; settlement finality checks; and a funded Stellar destination with the correct USDC trustline. Testnet and mainnet operation, signing authority, secret storage, audit logs, monitoring, and operator recovery are treated as separate control areas. The merchant fiat credit is based on the locked checkout TVL and remains pending until the destination settlement reaches its verified final state. The Mercuryo Stellar address is the custody and off-ramp destination, with its network, account readiness, and receiving asset details defined by the integration.

#### Proposed V2 underpayment, expiry, and wallet safeguards

Each V2 session is associated with one invoice and merchant, asset and source network, quoted fiat TVL, provider wallet or intent ID, deposit address, quote, and expiry. Verified source deposits accumulate against the original expected token amount, and the received balance reflects chain-finalized transfers. A partial payment leaves the invoice incomplete and the merchant credit pending. The customer continuation flow uses a signed, single-purpose, time-limited link to reopen the same store checkout and show the current remaining amount.

The active provider intent remains attached to the session while its quote and deposit address are valid. If the provider cannot safely extend the intent, a new intent is associated with the remaining balance, while late transfers to the expired intent remain separately reconcilable. Expired or failed sessions retain auditable public wallet and intent references, locked TVL, quote, received transfers, expiry, and provider status. Internal quarantine records preserve this information and custody references without sending assets to a quarantine address. Late deposits follow an explicit review, refund, or recovery state, with duplicate transfer and settlement protection. Incomplete, expired, or unverified deposits do not become completed merchant credits.

Circle retains custody of Circle-managed USDC wallet keys. For NEAR Intents, stored records contain the provider evidence required for payment and settlement reconciliation; the provider's custody and signing model determines any additional FlezPay key controls. Proposed protections include keeping FlezPay-controlled signer secrets out of checkout responses and payment records, restricted signer access, encrypted signing material, and transition logs that exclude secrets. Settlement jobs are idempotent and begin from verified source payments, safely retry the same provider operation, reconcile the final Stellar USDC transfer and trustline, and release pending merchant credit only after destination finality. These controls address replay, key exposure, stale-wallet, and accounting risks alongside provider, chain, and operational risks.

### Main code locations

| Area | Code |
| --- | --- |
| Supported assets and chains | [`api/crypto/chain_config.py`](api/crypto/chain_config.py) |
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
