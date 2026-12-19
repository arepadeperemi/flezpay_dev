"""Solana native and SPL wallet, balance, and fee helpers."""

import os
from decimal import Decimal

import requests
from mnemonic import Mnemonic
from solders.keypair import Keypair
from solders.pubkey import Pubkey

DEVNET_RPC_URL = "https://api.devnet.solana.com"
MAINNET_RPC_URL = "https://api.mainnet-beta.solana.com"
TOKEN_PROGRAM_ID = Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA")
ASSOCIATED_TOKEN_PROGRAM_ID = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
LAMPORTS_PER_SOL = 1_000_000_000
BASE_SIGNATURE_FEE_LAMPORTS = 5_000


def rpc_call(rpc_url, method, params):
    response = requests.post(
        rpc_url,
        json={"jsonrpc": "2.0", "method": method, "params": params, "id": 1},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("error") or "result" not in payload:
        raise RuntimeError(f"Solana RPC method {method} failed.")
    return payload["result"]


def get_rpc_url(*, testnet=False, rpc_url=None):
    if rpc_url:
        return rpc_url.strip()
    if testnet:
        variable = "CRYPTO_PAYMENT_V1_TESTNET_USDT_SOL_DEVNET_RPC_URL"
        default = DEVNET_RPC_URL
    else:
        variable = "SOLANA_MAINNET_RPC_URL"
        default = MAINNET_RPC_URL
    return os.getenv(variable, default).strip()


def get_usdt_mint(*, testnet=False, mint=None):
    if mint:
        return str(Pubkey.from_string(str(mint).strip()))
    variable = (
        "CRYPTO_PAYMENT_V1_TESTNET_USDT_SOL_DEVNET_TOKEN_CONTRACT"
        if testnet else "USDT_SOLANA_MAINNET_TOKEN_MINT"
    )
    value = os.getenv(variable, "").strip()
    if not value or value.startswith("REPLACE_"):
        raise RuntimeError(f"Set {variable} to the USDT SPL mint before generating a Solana deposit address.")
    return str(Pubkey.from_string(value))


def get_associated_token_address(owner, mint):
    owner_key = Pubkey.from_string(str(owner))
    mint_key = Pubkey.from_string(str(mint))
    address, _bump = Pubkey.find_program_address(
        [bytes(owner_key), bytes(TOKEN_PROGRAM_ID), bytes(mint_key)],
        ASSOCIATED_TOKEN_PROGRAM_ID,
    )
    return str(address)


def is_valid_pubkey(value):
    try:
        return len(bytes(Pubkey.from_string(str(value).strip()))) == 32
    except Exception:
        return False


def generate_keypair(*, testnet=False, mint=None):
    """Generate a random owner key and its USDT associated token account."""
    keypair = Keypair()
    owner = str(keypair.pubkey())
    token_mint = get_usdt_mint(testnet=testnet, mint=mint)
    return bytes(keypair).hex(), get_associated_token_address(owner, token_mint), owner


def derive_wallet(mnemonic, index, *, testnet=False, mint=None):
    """Derive a Solana key; return an ATA for SPL routes or owner for native SOL."""
    if not Mnemonic("english").check(mnemonic):
        raise ValueError("The configured Solana wallet seed is not a valid BIP-39 phrase.")
    path = f"m/44'/501'/{int(index)}'/0'"
    seed = Mnemonic("english").to_seed(mnemonic, passphrase="")
    keypair = Keypair.from_seed_and_derivation_path(seed, path)
    if mint is None:
        return bytes(keypair), str(keypair.pubkey()), path
    token_mint = get_usdt_mint(testnet=testnet, mint=mint)
    return bytes(keypair), get_associated_token_address(str(keypair.pubkey()), token_mint), path


class SolanaWallet:
    def __init__(self, *, testnet=False, rpc_url=None, token_mint=None, token_decimals=6):
        self.testnet = bool(testnet)
        self.rpc_url = get_rpc_url(testnet=self.testnet, rpc_url=rpc_url)
        self.token_mint = get_usdt_mint(testnet=self.testnet, mint=token_mint)
        self.token_decimals = int(token_decimals)

    def get_balance(self, token_account):
        account = rpc_call(self.rpc_url, "getAccountInfo", [
            str(token_account), {"encoding": "jsonParsed", "commitment": "confirmed"},
        ])
        value = account.get("value") or {}
        if not value:
            return Decimal("0")
        token_data = (value.get("data") or {}).get("parsed", {}).get("info", {})
        if str(token_data.get("mint") or "") != self.token_mint:
            raise ValueError("The Solana token account does not belong to the configured USDT mint.")
        result = rpc_call(self.rpc_url, "getTokenAccountBalance", [str(token_account), {"commitment": "confirmed"}])
        amount = result.get("value", {}).get("amount")
        decimals = int(result.get("value", {}).get("decimals", self.token_decimals))
        if decimals != self.token_decimals:
            raise RuntimeError("SPL token decimals do not match the configured USDT route.")
        return Decimal(str(amount or "0")) / Decimal(10**decimals)

    def get_native_balance(self, address):
        result = rpc_call(self.rpc_url, "getBalance", [str(address), {"commitment": "confirmed"}])
        return Decimal(int(result.get("value", 0))) / Decimal(LAMPORTS_PER_SOL)

    def get_gas_price(self, account_addresses=None):
        """Return the recent median priority price in micro-lamports per CU."""
        result = rpc_call(self.rpc_url, "getRecentPrioritizationFees", [account_addresses or []])
        fees = sorted(int(item.get("prioritizationFee", 0)) for item in result)
        return fees[len(fees) // 2] if fees else 0

    def estimate_gas_fee(self, *, compute_units=200_000, signatures=1, account_addresses=None):
        if int(compute_units) <= 0 or int(signatures) <= 0:
            raise ValueError("Compute units and signature count must be positive.")
        priority_micro_lamports = self.get_gas_price(account_addresses)
        total_lamports = int(signatures) * BASE_SIGNATURE_FEE_LAMPORTS
        total_lamports += (int(compute_units) * priority_micro_lamports + 999_999) // 1_000_000
        return {
            "fee_lamports": total_lamports,
            "fee_sol": Decimal(total_lamports) / Decimal(LAMPORTS_PER_SOL),
            "priority_micro_lamports_per_compute_unit": priority_micro_lamports,
        }
