# FlezPay

FlezPay is a business platform for merchants and vendors. It combines online storefronts, in-store POS, inventory, orders, payments, and business operations.

## Stablecoin checkout architecture

**V1 is the checkout and settlement operating model currently used by FlezPay.** It accepts supported crypto assets and networks, locks the merchant's fiat value when a checkout wallet is generated, verifies incoming payments, and relies on FlezPay operations to consolidate and trade funds before funding the payout partner.

**V2 is proposed.** It describes an automated Circle CCTP and NEAR Intents route into a Stellar USDC treasury. It is not the current settlement process, and its integrations are not complete.

## V1 — current checkout and manual settlement

V1 is designed for both online-store checkout and walk-in customers paying through a FlezPay POS terminal. The customer selects an asset and a supported chain. FlezPay generates a unique, expiring deposit wallet and records a fiat-value quote for that checkout.

### Payment and settlement lifecycle

1. **Create the order.** The online store or POS creates an invoice in the merchant's fiat currency. The crypto checkout is attached to that invoice.
2. **Select asset and chain.** The customer chooses one of the asset/network pairs enabled for checkout. The asset and chain catalogue is held in `CryptoAssets` and `CryptoAssetChains`; route-specific RPC, contract, decimals, and explorer settings come from `.env`.
3. **Quote and generate a wallet.** FlezPay gets the exchange rate, calculates the token amount, derives a unique wallet address, and sets an expiry. It records the invoice amount and currency, selected asset and chain, quote rate and timestamp, expected token amount, deposit address, derivation index, and expiry. This fiat quote is the checkout's **TVL (transaction value locked)**. FlezPay carries the exchange-rate exposure from quote creation until the funds are traded; a market-rate drop during that interval does not reduce the merchant's locked fiat sale value.
4. **Verify payment on the source chain.** The v1 scanners check the configured Bitcoin, EVM, and TRON routes. A payment is credited only after the configured token, destination, amount, and finality checks pass. Verified full payment completes the invoice and creates a pending merchant wallet credit. Underpayments are not credited as completed sales.
5. **Quarantine expired wallets.** If a quote expires unpaid or underpaid, the encrypted private key, public address, derivation details, TVL, quote rate, and expiry are placed in `CryptoPaymentV1Quarantine`. Late verified transfers update the quarantine record and do not count as a new merchant payment.
6. **Sweep to the off-ramp provider.** Each enabled asset/network route has a matching active `CryptoLedgerSweepWallet`. These destination addresses are supplied by the off-ramp/custody provider; Binance wallets are currently used. Sweeping funds from generated customer wallets to the configured Binance destination requires network fees. The v1 checkout amount must include the applicable sweep fee or fee buffer, and the fee should be tracked separately from the merchant's fiat sale value.
7. **Trade at end of business day.** FlezPay operations consolidate and manually trade the collected crypto on Binance. The market, liquidity, slippage, and trading risks in this step are borne by FlezPay. The rate locked at checkout protects the merchant's fiat value; it does not eliminate FlezPay's trading risk.
8. **Fund the payout partner.** FlezPay transfers the resulting payout liquidity to the Paystack partner wallet. This transfer has additional network/provider costs that FlezPay must account for in its operating economics and reconciliation.
9. **Settle merchant withdrawals.** The merchant's verified sale remains in the FlezPay wallet balance pending withdrawal. When the merchant who owns the store requests a withdrawal, Paystack executes the settlement to that merchant. The merchant bears the disbursement fee, which is charged to or deducted from the merchant's payout; Paystack provides the settlement service and does not bear that fee.

### Fee and risk responsibilities

| Stage | Cost or risk | Responsible party |
| --- | --- | --- |
| Customer wallet to Binance sweep | Chain fee or fee buffer, added to the customer's checkout amount | FlezPay calculates and discloses the fee; the customer pays the quoted amount, and FlezPay bears any shortfall or overrun |
| Trading collected crypto on Binance | Price movement, trading spread, slippage, and liquidity | FlezPay |
| Transfer of payout liquidity to Paystack | Additional transfer/provider fees | FlezPay accounts for these operating costs |
| Paystack merchant settlement | Merchant disbursement fee | The FlezPay merchant who owns the store |

The rate snapshot, quoted token amount, fee amount or buffer, received amount, and transaction references should be reconciled so the customer payment, FlezPay's conversion result, and merchant fiat liability can be compared independently.

### Operations and dashboards

The v1 process spans three operational surfaces:

| Surface | Operational responsibilities |
| --- | --- |
| FlezPay admin and merchant systems | Configure enabled asset/network routes and sweep destinations; monitor generated wallets, payment verification, quarantine, merchant balances, and withdrawal requests; reconcile invoices and ledger entries. |
| Binance | Receive route-specific sweep funds, consolidate balances, perform end-of-day trades, and provide trade/transfer records for reconciliation. |
| Paystack partner | Receive payout liquidity from FlezPay and execute settlement to merchants after withdrawal requests. The store-owning merchant bears the disbursement fee. |

### V1 implementation and operations

Online-store and in-store POS checkouts use the v1 crypto payment flow. The checkout API is under `/api/v1/store/checkout/crypto/`, the route catalog is `/api/v1/crypto-payments/routes/`, and POS payments use `/api/v1/pos/checkout/crypto/create/`.

V1 routes are database records keyed by asset and network. A route is exposed only when it matches the database asset/chain catalogue, is enabled, has valid environment-based chain parameters, and has a matching active sweep wallet. Supported adapters are Bitcoin native, EVM native/ERC-20 on BNB Smart Chain and Base, and TRON native/TRC-20. BTC, BNB, ETH, and TRX are native-asset routes; token routes such as USDC and USDT need a valid contract and decimals.

Payment addresses are derived from the encrypted `CRYPTO_PAYMENT_V1_HD_WALLET_SEED`. Private keys are encrypted at rest during an active session and moved into quarantine when a quote expires or is cancelled. Scheduled scanners check finalized EVM transfers, confirmed Bitcoin outputs through an Esplora-compatible API, and confirmed TRON activity through a TronGrid-compatible API. The expiry task quarantines expired unpaid and underpaid sessions.

### Wallet security controls

V1 deposit keys are derived server-side from the BIP-39 seed configured in `CRYPTO_PAYMENT_V1_HD_WALLET_SEED`. The seed is stored as an encrypted environment value and decrypted with `ENC_KEY` only by the application. The per-payment private key is encrypted with Fernet before it is saved; the active checkout session keeps it server-side, and the expiry/cancellation path moves the encrypted key into the quarantine record before clearing it from the active session. The checkout returns the public deposit address and payment details, not the private key. V1 session and quarantine admin pages exclude the private-key fields from display and editing.

V2 checkout scaffolding derives its EVM deposit addresses from the separately configured, encrypted `CRYPTO_PAYMENT_EVM_HD_WALLET_SEED`. The mnemonic is decrypted in the application process for derivation; the v2 payment session stores the public deposit address and derivation index, not a per-payment private key. The wallet-generation API used by the separate long-lived ledger wallets encrypts stored key material and addresses with Fernet via `ENC_KEY`; Circle-managed wallets store encrypted Circle wallet identifiers and set identifiers rather than locally generated blockchain private keys.

These controls protect secrets stored in the application database and keep seed phrases out of checkout records. They do not replace restricted production access to `ENC_KEY` and the seed variables, encrypted backups, key rotation and recovery procedures, database and host access controls, or careful handling of decrypted key material in process memory. Keep real secrets out of source control and logs; use placeholders in `.env.example`.

Payment generation, chain verification, expiry handling, quarantine, and pending merchant credit are part of the active checkout flow. Treasury consolidation and settlement operations are coordinated by FlezPay across the relevant operational dashboards: operators manage sweeps and Binance trading, fund the Paystack settlement balance, and reconcile merchant withdrawals. Paystack executes merchant settlement, and the store-owning merchant bears the disbursement fee.

The v1 session records the fiat amount, exchange rate, timestamp, expected token amount, and expiry. The checkout fee policy includes the applicable sweep fee or buffer in the customer amount due, separately from the merchant's locked fiat sale value.

The current quote service looks up the selected asset's price against the merchant currency and stores the rate and timestamp with the session. If the provider is unavailable, quote creation fails closed rather than using a hard-coded rate.

To seed the v1 catalogue and disabled testnet routes, run:

```bash
python manage.py seed_crypto_v1_testnet
```

This creates BTC/Bitcoin, BNB/BSC, ETH/Base, TRX/Tron, USDC/Base, and USDT/BSC and USDT/Tron rows. Testnet routes use BSC chain ID 97, Base Sepolia chain ID 84532, and TRON Nile. Base Sepolia uses `https://base-sepolia.drpc.org`; its explorer is `https://sepolia.basescan.org`. Route parameters are configured in `.env` with `CRYPTO_PAYMENT_V1_TESTNET_*` values. Create a matching active sweep wallet for every route and enable only routes that pass validation. The seed must be a valid encrypted value in `CRYPTO_PAYMENT_V1_HD_WALLET_SEED` before payment addresses can be generated.

## V2 — proposed Circle CCTP and NEAR Intents settlement

V2 proposes a different settlement architecture: after source-chain payment verification, FlezPay automatically converts supported USDC and USDT payments into USDC delivered to the configured static Stellar treasury address. That destination is operated by Mercuryo, a Stellar anchor, for subsequent off-ramp processing. This CCTP/NEAR flow is proposed only; it is not the v1 process currently used by FlezPay.

### Proposed routing

| Customer payment | Proposed settlement route | Treasury output |
| --- | --- | --- |
| USDC on a source chain supported by Circle CCTP | Circle CCTP burn, attestation, destination mint, and delivery to the treasury | USDC on Stellar |
| USDC already on Stellar | Verify and transfer directly to the treasury; no cross-chain swap | USDC on Stellar |
| USDC on BNB Smart Chain | NEAR Intents 1Click on mainnet | USDC on Stellar |
| USDT on Solana, BNB Smart Chain, Arbitrum, or TRON | NEAR Intents 1Click on mainnet | USDC on Stellar |

Circle CCTP domains are distinct from EVM chain IDs, and support must be checked against Circle's current list. BNB Smart Chain USDC is proposed to use NEAR Intents because it is not a Circle CCTP route. See [Circle's supported chains and domains](https://developers.circle.com/cctp/concepts/supported-chains-and-domains) and [Circle's Stellar CCTP guide](https://developers.circle.com/cctp/references/stellar).

NEAR Intents 1Click requires resolving origin and destination assets from its token catalog, requesting and committing a quote, sending the quoted deposit with any required memo, then tracking success, failure, or refund. Quotes, route availability, limits, and fees are dynamic; a quote must be validated before any source funds are sent. See the [NEAR Intents 1Click guide](https://docs.agentsonintents.com/integration/distribution-channels/1click-api/quickstart/making-a-request) and [current route limits](https://docs.agentsonintents.com/resources/swap-limits).

Environment selection must be explicit for each proposed v2 route. Use a supported CCTP testnet only with testnet source funds; use mainnet only with mainnet source funds. The proposed NEAR Intents routes are mainnet-only and must not receive testnet funds.

### Proposed v2 payment and ledger requirements

The same checkout can serve an online order or POS sale, but each v2 payment intent must persist:

- A unique payment ID and the related order or POS invoice.
- Merchant ID, fiat order amount, currency, asset, source chain, token contract, and expected amount.
- The exchange-rate quote and timestamp, creation time, expiry, and payment state.
- Verified source transaction hash, block/slot, event index, and amount received.
- CCTP message and attestation references or NEAR quote and deposit references.
- Destination transaction hash, settlement state, and reconciliation details.

The merchant fiat credit must use the locked order amount. Payment verification, treasury settlement, and withdrawal remain separate auditable states. Duplicate events, underpayments, overpayments, expired intents, delayed settlement, and refunds require explicit handling.

The repository contains v2 configuration, data models, a NEAR 1Click client, and an EVM scanner, but it does not implement the end-to-end CCTP or NEAR settlement workers. No Circle burn/attestation/mint flow or NEAR source-wallet deposit/sign/broadcast flow is currently connected to verified v2 payments. Do not treat v2 configuration or models as evidence that funds are being bridged.

V2 wallet protection currently covers deposit address generation and custody records: the encrypted HD seed is decrypted only in application memory for derivation, while the checkout session stores the deposit address and derivation index instead of the derived private key. V2 settlement signing and custody are not implemented, so there is no production CCTP/NEAR signing key flow to describe as protected. Any future settlement signer must use separately controlled secrets, least-privilege access, and audited signing and recovery procedures before settlement is enabled.

V2 scaffolding includes `CryptoWalletTransfer` and `WalletSettlement` records, route and CCTP configuration, and a NEAR 1Click catalog/quote/status client. The EVM scanner tracks v2 source transfers separately from v1. The v2 execution flags remain disabled. The proposed NEAR route is mainnet-only; route environment must be explicit so testnet funds are never sent to a mainnet intent.

## V2 implementation status

Circle CCTP and NEAR Intents settlement are proposed for v2. The v2 EVM scanner is separate from v1, and settlement execution is not implemented. Any future Mercuryo Stellar destination requires the correct network, active account, USDC trustline, and sufficient XLM for Stellar operations. Mainnet and testnet must be configured and verified separately.

### Wallet API and settlement scaffolding

The general wallet API exposes the asset/network options in `api/crypto/chain_config.py`; `api/crypto/wallet_generation.py` and `api/crypto/usdt.py` create encrypted, longer-lived wallet records for that API. Those wallets are separate from v1's expiring, per-checkout wallets. Circle, Stellar, and NEAR configuration in `.env` and `.env.example` is scaffolding for the proposed v2 settlement work and does not enable an automated bridge or payout.

### Proposed v2 work

1. Build a v2 dispatcher that starts only after a source transfer is verified and safely retries without double-spending.
2. Add Circle CCTP source drivers, attestation polling, Stellar destination execution, and completion reconciliation for enabled USDC v2 routes.
3. Add NEAR quote persistence, secure source-wallet deposit signing/broadcast, status polling, and refund/timeout handling for v2 USDT and BNB Smart Chain USDC.
4. Add operational monitoring, reconciliation, incident recovery, and strict sandbox/mainnet separation before enabling v2 settlement execution.

## Main code locations

| Area | Code |
| --- | --- |
| Supported assets and chains | [`api/crypto/chain_config.py`](api/crypto/chain_config.py) |
| Generated wallet API | [`api/crypto/views.py`](api/crypto/views.py), [`api/crypto/wallet_generation.py`](api/crypto/wallet_generation.py), [`api/crypto/usdt.py`](api/crypto/usdt.py) |
| Online-store and POS v1/v2 checkout API | [`crypto_payments/views.py`](crypto_payments/views.py), [`crypto_payments/urls.py`](crypto_payments/urls.py) |
| V1 sessions, route configuration, verification, and sweep queue | [`crypto_payments/models.py`](crypto_payments/models.py), [`crypto_payments/v1_services.py`](crypto_payments/v1_services.py) |
| V1 Bitcoin, EVM, and TRON scanners | [`crypto_payments/v1_tasks.py`](crypto_payments/v1_tasks.py) |
| V2 multi-network EVM transfer scanner | [`crypto_payments/tasks.py`](crypto_payments/tasks.py), [`crypto_payments/evm_logs.py`](crypto_payments/evm_logs.py) |
| NEAR Intents 1Click client scaffold | [`crypto_payments/near_intents.py`](crypto_payments/near_intents.py) |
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

V1 chain scanners and expiry handling run through Celery Beat. Enable a route only after its chain ID, RPC URL, token contract, decimals, finality depth, explorer URL, valid sweep destination, and operational support are configured. Keep real API keys, entity secrets, mnemonic seeds, and signing keys out of source control and logs. Keep testnet and mainnet credentials and treasury readiness separate.

## Product overview

FlezPay provides online storefronts, in-store POS, inventory, orders, payments, and business tools. Its current stablecoin checkout model gives merchants a fiat-valued pending balance while FlezPay operates the conversion and payout process. Automated CCTP and NEAR Intents settlement is a proposed v2 evolution.

## License

This codebase is distributed for product evaluation, architectural review, and partner integration testing. All rights reserved by FlezPay.
