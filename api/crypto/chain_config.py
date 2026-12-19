"""Single source of truth for asset/network combinations and Circle chain codes."""

BLOCKCHAINS = {
    "mainnet": (
        "MATIC", "ARB", "AVAX", "BASE", "SOL",
    ),
    "testnet": (
        "MATIC-AMOY", "ARB-SEPOLIA", "AVAX-FUJI",
        "BASE-SEPOLIA", "SOL-DEVNET",
    ),
}

_USDC_NAMES = {
    "MATIC": "Polygon",
    "ARB": "Arbitrum",
    "AVAX": "Avalanche",
    "BASE": "Base",
    "SOL": "Solana",
    "MATIC-AMOY": "Polygon Amoy (Testnet)",
    "ARB-SEPOLIA": "Arbitrum Sepolia (Testnet)",
    "AVAX-FUJI": "Avalanche Fuji (Testnet)",
    "BASE-SEPOLIA": "Base Sepolia (Testnet)",
    "SOL-DEVNET": "Solana Devnet",
}

# Circle's API uses these blockchain codes when creating USDC wallets.
ASSET_CHAINS = {
    "USDC": {
        code: {"name": _USDC_NAMES[code], "circle_network": code}
        for code in (*BLOCKCHAINS["mainnet"], *BLOCKCHAINS["testnet"])
    },
    # USDT remains locally generated and is not routed through Circle Wallets.
    "USDT": {
        "SOL": {"name": "Solana", "circle_network": None},
        "SOL-DEVNET": {"name": "Solana Devnet", "circle_network": None},
        "BASE": {"name": "Base", "circle_network": None},
        "BASE-SEPOLIA": {"name": "Base Sepolia (Testnet)", "circle_network": None},
        "MATIC": {"name": "Polygon", "circle_network": None},
        "MATIC-AMOY": {"name": "Polygon Amoy (Testnet)", "circle_network": None},
        "BSC": {"name": "BNB Smart Chain", "circle_network": None},
        "ARB": {"name": "Arbitrum", "circle_network": None},
        "TRON": {"name": "Tron", "circle_network": None},
    },
}

SUPPORTED_ASSET_CHAINS = {
    asset: frozenset(chains) for asset, chains in ASSET_CHAINS.items()
}

CHAIN_ALIASES = {
    "SOL": "SOL",
    "SOLANA": "SOL",
    "SOL DEVNET": "SOL-DEVNET",
    "SOLANA DEVNET": "SOL-DEVNET",
    "ETH SEPOLIA": "ETH-SEPOLIA",
    "ARB SEPOLIA": "ARB-SEPOLIA",
    "AVAX FUJI": "AVAX-FUJI",
    "BASE SEPOLIA": "BASE-SEPOLIA",
    "MATIC AMOY": "MATIC-AMOY",
    "POLYGON AMOY": "MATIC-AMOY",
    "BSC": "BSC",
    "BNB": "BSC",
    "BNB SMART CHAIN": "BSC",
    "BINANCE SMART CHAIN": "BSC",
    "ARB": "ARB",
    "ARBITRUM": "ARB",
    "ARBITRUM ONE": "ARB",
    "ETH": "ETH",
    "ETHEREUM": "ETH",
    "MATIC": "MATIC",
    "POLYGON": "MATIC",
    "AVAX": "AVAX",
    "AVALANCHE": "AVAX",
    "BASE": "BASE",
    "TRON": "TRON",
    "TRX": "TRON",
}


def normalize_chain(chain):
    """Normalize a Circle chain code or common display name."""
    label = str(chain or "").strip().upper().replace("_", " ").replace("-", " ")
    return CHAIN_ALIASES.get(label) or (label.replace(" ", "-") if label in SUPPORTED_ASSET_CHAINS["USDC"] else None)


def chain_environment(chain):
    """Return ``mainnet`` or ``testnet`` for an allowed USDC Circle chain."""
    code = str(chain or "").strip().upper()
    for environment, chains in BLOCKCHAINS.items():
        if code in chains:
            return environment
    return None
