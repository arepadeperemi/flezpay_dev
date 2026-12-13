# FlezPay

FlezPay is a business platform for merchants and vendors. It brings together an online store, in-store POS, inventory, orders, payments, and business operations.

This README describes the intended stablecoin checkout and settlement design and identifies the parts that are already present in the repository. The end-to-end Circle CCTP and NEAR Intents settlement flow is still being built; configuration and data models alone do not mean funds can currently be bridged.

## Stablecoin checkout: intended flow

The same payment lifecycle is intended for both an online store order and a walk-in sale at a FlezPay POS terminal.

1. **Create a payment intent.** The checkout or POS sends its order reference, merchant, fiat currency, and fiat total to FlezPay. FlezPay records the fiat amount and currency, the exchange-rate snapshot, the token amount due, selected asset and chain, and an expiry time.
2. **Choose the asset and chain.** The customer chooses USDC or USDT and a chain supported for that asset and route. FlezPay creates or assigns a unique deposit address for that payment intent and returns the amount due, expiry, QR code, and payment status.
3. **Lock the merchant's fiat value.** The payment intent keeps the original fiat amount and rate snapshot for its lifetime. A later market-rate change does not change the merchant's fiat sale value. If the quote expires, checkout should obtain a new quote before accepting payment against it.
4. **Verify the source-chain payment.** FlezPay verifies the network, token contract, recipient address, amount, transaction finality, and payment-intent reference. Duplicate events must be idempotent. The online order or POS sale is marked paid only after backend verification.
5. **Record the merchant credit.** After successful payment verification, FlezPay records the sale's locked fiat value in the merchant's pending-withdrawal balance. The merchant dashboard shows the fiat value and withdrawal status; it does not expose customer deposit keys or require the merchant to manage crypto.
6. **Settle into the Stellar treasury.** FlezPay routes USDC through Circle CCTP where the source network supports USDC CCTP. USDT is routed through NEAR Intents 1Click on mainnet to USDC on Stellar. BNB Smart Chain USDC also uses NEAR Intents because Circle CCTP does not support USDC on BNB Smart Chain. Both routes target the configured static Stellar USDC treasury address.
7. **Process merchant withdrawal.** On a merchant withdrawal request, FlezPay sends the corresponding fiat payout request through its configured off-ramp process. The static Stellar USDC treasury wallet belongs to Mercuryo, a Stellar anchor, and serves as the treasury/off-ramp destination. The treasury's secret key must remain in controlled server-side secret storage and must never be exposed to customers or merchants.

### Asset routing

| Customer payment | Intended settlement route | Treasury output |
| --- | --- | --- |
| USDC on a non-Stellar source chain where CCTP supports USDC | Circle CCTP burn, Circle attestation, then destination mint/forward | USDC on Stellar |
| USDC already on Stellar | Verify and transfer directly to the treasury; no cross-chain swap | USDC on Stellar |
| USDC on BNB Smart Chain | NEAR Intents 1Click on mainnet | USDC on Stellar |
| USDT on Solana, BNB Smart Chain, Arbitrum, or Tron | NEAR Intents 1Click on mainnet | USDC on Stellar |

The chain and token catalog, CCTP domains, testnet deployments, liquidity, quote minimums, fees, and token contracts must be checked at runtime or maintained in server configuration. Do not infer support from a chain name alone. Circle lists CCTP domains separately from EVM chain IDs and currently excludes USDC on BNB Smart Chain; see [Circle's supported chains and domains](https://developers.circle.com/cctp/concepts/supported-chains-and-domains). Stellar CCTP delivery uses Circle's Stellar forwarder and destination instructions; see [Circle's Stellar CCTP guide](https://developers.circle.com/cctp/references/stellar).

Environment selection must be explicit on each payment intent: use a supported testnet route for testnet source funds and mainnet for mainnet source funds. Never send testnet funds to a mainnet route. The intended USDT/NEAR route is mainnet-only.

NEAR Intents uses the 1Click lifecycle: resolve the origin and destination assets from its token catalog, create a committed quote, send the quoted origin-chain deposit with any required memo, then poll status until the swap succeeds, fails, or refunds. See the [NEAR Intents 1Click guide](https://docs.agentsonintents.com/integration/distribution-channels/1click-api/quickstart/making-a-request) and [current route limits](https://docs.agentsonintents.com/resources/swap-limits). Quotes and route availability are dynamic; a quote must be validated before funds are sent.

### Checkout session and ledger requirements

Each online or POS payment intent should persist, at minimum:

- A unique payment ID and its online order or POS sale reference.
- Merchant ID, fiat order amount, and fiat currency.
- Selected asset, source chain, expected token amount, token contract, and destination address.
- Exchange-rate value and timestamp used to calculate the expected token amount.
- Creation time, expiry time, and payment status.
- Verified source transaction hash, block or slot, event index, and received amount.
- Settlement route, quote or CCTP message/attestation references, destination transaction hash, and settlement status.

The fiat credit is derived from the recorded sale amount, not from the token's market rate at a later time. Source payment verification, cross-chain settlement, and fiat withdrawal are separate states and must be auditable independently. Underpayments, overpayments, expired intents, refunds, duplicate events, and delayed settlement need explicit handling.

## What the repository currently implements

The following describes the code currently present; it is not a claim that the target flow above is complete.

### Online-store checkout

The crypto checkout API is mounted under `/api/store/checkout/crypto/` in [`crypto_payments/urls.py`](crypto_payments/urls.py). Online store and authenticated POS endpoints use the same payment-session service. Online checkout loads its asset/network options from `/api/crypto-payments/routes/` and sends the chosen `asset` and `chain` to the payment-intent API. A route must resolve to an explicitly enabled EVM entry in `CRYPTO_PAYMENT_CHAINS_JSON`; the service no longer hardcodes Arc as the active network.

The current quote service fetches a USDC/currency rate and stores the rate and timestamp with the session. If the rate provider fails, checkout now fails closed instead of issuing a quote using a hard-coded fallback. A production-approved pricing source and rate policy are still required.

The scheduled `scan_finalized_evm_transfers` task scans every allowlisted EVM network and token contract, with a separate finalized block cursor and confirmation depth for each network. Transfer records retain the correct token decimals. Verified payments create an idempotent pending `stablecoin_checkout` fiat credit, visible in `pending_stablecoin_credits`; it is excluded from spendable balance. A `CryptoPaymentSettlement` record captures the configured route and remains `waiting_config` until a CCTP or NEAR settlement worker exists. `complete_verified_settlement` requires source evidence and a destination transaction hash from its trusted caller. EVM deposit key derivation uses `CRYPTO_PAYMENT_EVM_HD_WALLET_SEED` and fails closed when the encrypted seed is missing or invalid.

### Wallet generation and route scaffolding

- [`api/crypto/chain_config.py`](api/crypto/chain_config.py) defines asset/network options exposed by the wallet API.
- [`api/crypto/wallet_generation.py`](api/crypto/wallet_generation.py) and [`api/crypto/usdt.py`](api/crypto/usdt.py) generate encrypted wallet records for those wallet options. Those long-lived deposit wallets are separate from the expiring, per-checkout EVM payment address.
- [`crypto_payments/models.py`](crypto_payments/models.py) contains `CryptoWalletTransfer` and `WalletSettlement` records intended to track verified deposits and CCTP/NEAR settlement progress.
- [`crypto_payments/near_intents.py`](crypto_payments/near_intents.py) contains a mainnet 1Click token-catalog, quote, and status client. It does not yet send source-chain funds or connect verified deposits to a settlement worker.
- [`crypto_payments/config.py`](crypto_payments/config.py) and [`flezpay/settings.py`](flezpay/settings.py) expose settlement configuration, with routes disabled by default until configured.
- `.env` and `.env.example` contain placeholders for the Stellar treasury destination, chain RPCs, signer references, and the route allowlist. The allowlist defaults to empty and all CCTP/NEAR execution flags remain disabled.

### Work still required to complete the flow

The repository does not yet have the end-to-end production flow that links the pieces above. In particular, it still needs:

1. A shared frontend payment-intent flow for online-store checkout and POS. The POS API currently attaches to an existing pending invoice, but the POS sale creation and UI are not wired to it.
2. Chain-specific source monitoring for non-EVM networks such as Solana and Tron. The generic scanner and current online network picker handle configured EVM networks only; they must not be used for non-EVM chains.
3. A settlement dispatcher that starts only after a source transfer is verified and is safe to retry without double-spending.
4. Circle CCTP source drivers, attestation polling, Stellar destination execution, and completion reconciliation for each enabled USDC route.
5. NEAR Intents quote persistence, secure source-wallet deposit signing/broadcast, quote-status polling, and refund/timeout handling for USDT and BNB Smart Chain USDC.
6. A full merchant withdrawal state machine shared by online orders and POS sales. Pending credits and a settlement completion/release operation now exist, but there is no configured withdrawal/off-ramp workflow that consumes them.
7. Destination readiness checks for the Mercuryo-operated Stellar treasury, including the correct network, account activation, USDC trustline, and sufficient XLM for Stellar operations.
8. Operational monitoring, reconciliation, failure recovery, and sandbox/mainnet separation before enabling any settlement flag.

Until these pieces are connected and verified, do not enable mainnet settlement flags or treat a generated deposit wallet or quote as a completed payment/settlement.

## Main code locations

| Area | Code |
| --- | --- |
| Supported assets and chains | [`api/crypto/chain_config.py`](api/crypto/chain_config.py) |
| Generated wallet API | [`api/crypto/views.py`](api/crypto/views.py), [`api/crypto/wallet_generation.py`](api/crypto/wallet_generation.py), [`api/crypto/usdt.py`](api/crypto/usdt.py) |
| Online-store and POS stablecoin checkout API | [`crypto_payments/views.py`](crypto_payments/views.py), [`crypto_payments/urls.py`](crypto_payments/urls.py) |
| Online checkout session, transfer verification, invoice credit | [`crypto_payments/models.py`](crypto_payments/models.py), [`crypto_payments/services.py`](crypto_payments/services.py) |
| Multi-network EVM transfer scanner | [`crypto_payments/tasks.py`](crypto_payments/tasks.py), [`crypto_payments/evm_logs.py`](crypto_payments/evm_logs.py) |
| NEAR Intents 1Click client | [`crypto_payments/near_intents.py`](crypto_payments/near_intents.py) |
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

The EVM transfer scanner runs as a Celery Beat task. Enable a network only after its chain ID, RPC URL, token contracts, decimals, finality depth, explorer URL, and signing/settlement support are configured. Solana, Tron, and Stellar need their own protocol-specific payment monitors and address handling.

The `.env.example` file includes placeholders for Circle credentials, Stellar treasury configuration, CCTP chain configuration, NEAR Intents, and source RPC URLs. Keep real API keys, entity secrets, mnemonic seeds, and Stellar secret keys out of source control and logs. Testnet and mainnet credentials and treasury readiness must be managed separately.

## Product overview

FlezPay combines online storefronts, in-store sales through POS, inventory, orders, payments, and business management tools for merchants and vendors. Stablecoin checkout is intended to let a customer's USDC or USDT payment settle into a fiat-valued merchant balance while FlezPay manages verification, cross-chain settlement, and the merchant's later withdrawal.

## License

This codebase is distributed for product evaluation, architectural review, and partner integration testing. All rights reserved by FlezPay.
