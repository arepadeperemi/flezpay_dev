"""Generate ephemeral USDT testnet wallet keypairs without database access."""

from django.core.management.base import BaseCommand, CommandError

from api.crypto.usdt import _CHAIN_GENERATORS


TEST_NETWORKS = {
    "solana-devnet": ("Solana Devnet", "SOL"),
    "bsc-testnet": ("BNB Smart Chain Testnet (chain ID 97)", "BSC"),
    "arbitrum-sepolia": ("Arbitrum Sepolia (chain ID 421614)", "ARB"),
    "tron-nile": ("Tron Nile Testnet", "TRON"),
}


class Command(BaseCommand):
    help = "Generate ephemeral USDT testnet wallet keypairs (no account or database required)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--chain",
            choices=["all", *TEST_NETWORKS.keys()],
            default="all",
            help="Test network to generate (default: all)",
        )
        parser.add_argument(
            "--show-private-keys",
            action="store_true",
            help="Print private keys for testnet use; handle and store them securely",
        )

    def handle(self, *args, **options):
        selected_chain = options["chain"]
        chains = TEST_NETWORKS if selected_chain == "all" else {selected_chain: TEST_NETWORKS[selected_chain]}
        results = []

        try:
            for network_name, generator_chain in chains.values():
                private_key, address = _CHAIN_GENERATORS[generator_chain]()
                results.append((network_name, address, private_key))
        except Exception as exc:
            raise CommandError("Could not generate testnet wallet keys") from exc

        self.stdout.write(self.style.WARNING("TESTNET WALLETS — generated locally; no database records created."))
        for network_name, address, private_key in results:
            self.stdout.write(f"{network_name}: {address}")
            if options["show_private_keys"]:
                self.stdout.write(f"  private key: {private_key}")

        if options["show_private_keys"]:
            self.stdout.write(self.style.WARNING("Private keys were printed. Use testnet funds only and do not reuse these keys."))
        else:
            self.stdout.write("Private keys were not displayed. Use --show-private-keys only when needed for testing.")
        self.stdout.write(
            "This generates keypairs only. It does not connect to testnets, fund wallets, or verify/deploy USDT contracts."
        )
