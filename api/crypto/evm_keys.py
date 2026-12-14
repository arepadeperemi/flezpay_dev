"""Shared deterministic EVM key derivation for v1 chain adapters."""


def derive_wallet(mnemonic, index):
    from eth_account import Account

    Account.enable_unaudited_hdwallet_features()
    path = f"m/44'/60'/0'/0/{index}"
    account = Account.from_mnemonic(mnemonic, account_path=path)
    return bytes(account.key), account.address, path
