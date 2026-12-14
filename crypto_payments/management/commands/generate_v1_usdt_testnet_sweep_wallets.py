"""Derive BSC testnet and TRON Nile USDT sweep addresses from the v1 seed."""

from types import SimpleNamespace

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from crypto_payments.v1_wallets import derive_v1_wallet, reserve_v1_index


class Command(BaseCommand):
    help = (
        'Generate separate USDT sweep wallet addresses for BSC testnet and '
        'TRON Nile using the configured v1 HD seed.'
    )

    @transaction.atomic
    def handle(self, *args, **options):
        wallets = (
            ('BSC', 'erc20'),
            ('TRON', 'trc20'),
        )
        results = []
        try:
            for network, protocol in wallets:
                route = SimpleNamespace(
                    asset='USDT',
                    network=network,
                    protocol=protocol,
                    is_testnet=True,
                )
                # Reserve from the same global counter as payment wallets to
                # prevent HD path/index collisions with generated checkout wallets.
                index = reserve_v1_index(route)
                address, derivation_path = derive_v1_wallet(route, index)
                results.append((network, address, index, derivation_path))
        except Exception as exc:
            raise CommandError(
                'Could not derive testnet sweep wallets. Check the encrypted '
                'CRYPTO_PAYMENT_V1_HD_WALLET_SEED and encryption key.'
            ) from exc

        self.stdout.write(self.style.SUCCESS('USDT testnet sweep addresses:'))
        for network, address, index, derivation_path in results:
            environment = 'BSC testnet (chain ID 97)' if network == 'BSC' else 'TRON Nile testnet'
            self.stdout.write(f'{network} — {environment}')
            self.stdout.write(f'  Address: {address}')
            self.stdout.write(f'  Derivation index: {index}')
            self.stdout.write(f'  Derivation path: {derivation_path}')

        self.stdout.write(
            '\nAdd/update active CryptoLedgerSweepWallet rows with asset=USDT, '
            'asset_chain=BSC or TRON, and the matching address. '
            'The private keys are not printed; they remain derivable from the '
            'configured v1 seed and the paths above.'
        )
