"""Single source of truth for supported deposit asset and chain combinations."""

ASSET_CHAINS = {
    "USDC": {
        "ETH": {"name": "Ethereum", "circle_network": "ETH"},
        "ETH-SEPOLIA": {"name": "Ethereum Sepolia (Testnet)", "circle_network": "ETH-SEPOLIA"},
        "MATIC": {"name": "Polygon", "circle_network": "MATIC"},
        "SOL": {"name": "Solana", "circle_network": "SOL"},
        "SOL-DEVNET": {"name": "Solana Devnet", "circle_network": "SOL-DEVNET"},
        "MATIC-AMOY": {"name": "Polygon Amoy", "circle_network": "MATIC-AMOY"},
        "ARB": {"name": "Arbitrum", "circle_network": "ARB"},
        "ARB-SEPOLIA": {"name": "Arbitrum Sepolia (Testnet)", "circle_network": "ARB-SEPOLIA"},
        "AVAX": {"name": "Avalanche", "circle_network": "AVAX"},
        "AVAX-FUJI": {"name": "Avalanche Fuji (Testnet)", "circle_network": "AVAX-FUJI"},
        "BASE": {"name": "Base", "circle_network": "BASE"},
        "BASE-SEPOLIA": {"name": "Base Sepolia (Testnet)", "circle_network": "BASE-SEPOLIA"},
        "ARC-TESTNET": {"name": "Arc Testnet", "circle_network": None},
        "BSC": {"name": "BNB Smart Chain", "circle_network": None},
        "STELLAR": {"name": "Stellar", "circle_network": None},
        "STELLAR-TESTNET": {"name": "Stellar Testnet", "circle_network": None},
    },
    "USDT": {
        "SOL": {"name": "Solana", "circle_network": None},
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
    "ETH SEPOLIA": "ETH-SEPOLIA",
    "ARB SEPOLIA": "ARB-SEPOLIA",
    "AVAX FUJI": "AVAX-FUJI",
    "BASE SEPOLIA": "BASE-SEPOLIA",
    "ARC": "ARC-TESTNET",
    "ARC TESTNET": "ARC-TESTNET",
    "STELLAR TESTNET": "STELLAR-TESTNET",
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
    "MATIC AMOY": "MATIC-AMOY",
    "POLYGON AMOY": "MATIC-AMOY",
    "AVAX": "AVAX",
    "AVALANCHE": "AVAX",
    "BASE": "BASE",
    "STELLAR": "STELLAR",
    "XLM": "STELLAR",
    "TRON": "TRON",
    "TRX": "TRON",
}


def normalize_chain(chain):
    """Normalize a supported chain ID or common display name."""
    label = str(chain or "").strip().upper().replace("_", " ").replace("-", " ")
    return CHAIN_ALIASES.get(label)
