"""Shared EVM wallet, token balance, and fee helpers for checkout chains."""

import re
from decimal import Decimal

import requests
from eth_account import Account

from api.crypto.evm_keys import derive_wallet as _derive_wallet


def derive_wallet(mnemonic, index):
    return _derive_wallet(mnemonic, index)


def generate_keypair():
    account = Account.create()
    return account.key.hex(), account.address


class EvmWallet:
    def __init__(self, *, chain_id, native_symbol, rpc_url, token_contract=None, token_decimals=6):
        self.chain_id = int(chain_id)
        self.native_symbol = native_symbol
        self.rpc_url = rpc_url.rstrip("/")
        self.token_contract = str(token_contract or "").strip()
        self.token_decimals = int(token_decimals)

    def _rpc(self, method, params):
        response = requests.post(
            self.rpc_url,
            json={"jsonrpc": "2.0", "method": method, "params": params, "id": 1},
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("error") or "result" not in payload:
            raise RuntimeError(f"{method} failed on chain {self.chain_id}.")
        return payload["result"]

    def validate_chain(self):
        actual = int(self._rpc("eth_chainId", []), 16)
        if actual != self.chain_id:
            raise RuntimeError(f"RPC chain ID mismatch: expected {self.chain_id}, got {actual}.")
        return actual

    def get_native_balance(self, address):
        self.validate_chain()
        raw = int(self._rpc("eth_getBalance", [address, "latest"]), 16)
        return Decimal(raw) / Decimal(10**18)

    def get_balance(self, address, *, token_contract=None, decimals=None):
        contract = str(token_contract or self.token_contract).strip()
        if not re.fullmatch(r"0x[a-fA-F0-9]{40}", contract):
            raise ValueError("A valid ERC-20 token contract is required.")
        owner = str(address or "").strip()
        if not re.fullmatch(r"0x[a-fA-F0-9]{40}", owner):
            raise ValueError("A valid EVM wallet address is required.")
        self.validate_chain()
        data = "0x70a08231" + owner[2:].lower().rjust(64, "0")
        raw = int(self._rpc("eth_call", [{"to": contract, "data": data}, "latest"]), 16)
        token_decimals = self.token_decimals if decimals is None else int(decimals)
        return Decimal(raw) / Decimal(10**token_decimals)

    def get_gas_price(self):
        self.validate_chain()
        return int(self._rpc("eth_gasPrice", []), 16)

    def estimate_gas_fee(self, sender, destination, amount_raw, *, token_contract=None):
        contract = str(token_contract or self.token_contract).strip()
        recipient = str(destination or "").strip()
        if not re.fullmatch(r"0x[a-fA-F0-9]{40}", contract):
            raise ValueError("A valid ERC-20 token contract is required.")
        if not re.fullmatch(r"0x[a-fA-F0-9]{40}", recipient):
            raise ValueError("A valid EVM destination address is required.")
        if not re.fullmatch(r"0x[a-fA-F0-9]{40}", str(sender or "")):
            raise ValueError("A valid EVM sender address is required.")
        raw_amount = int(amount_raw)
        if raw_amount <= 0:
            raise ValueError("The transfer amount must be positive.")
        data = "0xa9059cbb" + recipient[2:].lower().rjust(64, "0") + hex(raw_amount)[2:].rjust(64, "0")
        self.validate_chain()
        gas_units = int(self._rpc("eth_estimateGas", [{"from": sender, "to": contract, "data": data}]), 16)
        gas_price = int(self._rpc("eth_gasPrice", []), 16)
        fee_wei = gas_units * gas_price
        return {
            "gas_units": gas_units,
            "gas_price_wei": gas_price,
            "fee_native": Decimal(fee_wei) / Decimal(10**18),
            "native_asset": self.native_symbol,
        }
