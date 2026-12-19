"""Polygon PoS and Amoy USDT wallet, balance, and gas helpers."""

import os

from api.crypto.evm_wallet import EvmWallet, derive_wallet, generate_keypair

MAINNET_CHAIN_ID = 137
TESTNET_CHAIN_ID = 80002
MAINNET_RPC_URL = "https://polygon-rpc.com"
TESTNET_RPC_URL = "https://rpc-amoy.polygon.technology"


class PolygonWallet(EvmWallet):
    def __init__(self, *, testnet=False, rpc_url=None, token_contract=None, token_decimals=6):
        self.testnet = bool(testnet)
        contract_var = (
            "CRYPTO_PAYMENT_V1_TESTNET_USDT_MATIC_AMOY_TOKEN_CONTRACT"
            if self.testnet else "USDT_POLYGON_MAINNET_TOKEN_CONTRACT"
        )
        super().__init__(
            chain_id=TESTNET_CHAIN_ID if self.testnet else MAINNET_CHAIN_ID,
            native_symbol="POL",
            rpc_url=rpc_url or os.getenv(
                "POLYGON_AMOY_RPC_URL" if self.testnet else "POLYGON_RPC_URL",
                TESTNET_RPC_URL if self.testnet else MAINNET_RPC_URL,
            ),
            token_contract=token_contract or os.getenv(contract_var, ""),
            token_decimals=token_decimals,
        )
