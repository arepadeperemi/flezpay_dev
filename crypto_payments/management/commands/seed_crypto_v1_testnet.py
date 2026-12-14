"""Seed the v1 asset catalogue and testnet route placeholders safely."""
import os

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.models import CryptoAssets, CryptoAssetChains
from crypto_payments.models import CryptoPaymentV1Route
from crypto_payments.v1_services import get_enabled_v1_routes, v1_wallet_seed_is_valid


ASSETS = {
    'BTC': ('Bitcoin', [('BITCOIN', 'Bitcoin', 'Bitcoin testnet')]),
    'BNB': ('BNB', [('BSC', 'BNB Smart Chain', 'BNB Smart Chain testnet')]),
    'ETH': ('Ether', [('BASE', 'Base', 'Base Sepolia testnet')]),
    'TRX': ('TRON', [('TRON', 'TRON', 'TRON Nile testnet')]),
    'USDC': ('USDC', [('BASE', 'Base', 'Base Sepolia testnet')]),
    'USDT': ('USDT', [
        ('BSC', 'BNB Smart Chain', 'BNB Smart Chain testnet'),
        ('TRON', 'TRON', 'TRON Nile testnet'),
    ]),
}

ROUTES = [
    # asset, network, protocol, quote ID, decimals, EVM chain ID, env suffix
    ('BTC', 'BITCOIN', 'bitcoin', 'bitcoin', 8, None, 'BTC_BITCOIN'),
    ('BNB', 'BSC', 'evm_native', 'binancecoin', 18, 97, 'BNB_BSC'),
    ('ETH', 'BASE', 'evm_native', 'ethereum', 18, 84532, 'ETH_BASE'),
    ('TRX', 'TRON', 'tron_native', 'tron', 6, None, 'TRX_TRON'),
    ('USDC', 'BASE', 'erc20', 'usd-coin', 6, 84532, 'USDC_BASE'),
    ('USDT', 'BSC', 'erc20', 'tether', 18, 97, 'USDT_BSC'),
    ('USDT', 'TRON', 'trc20', 'tether', 6, None, 'USDT_TRON'),
]


def _env(suffix, field, default=''):
    return os.getenv(f'CRYPTO_PAYMENT_V1_TESTNET_{suffix}_{field}', default).strip()


class Command(BaseCommand):
    help = 'Seed v1 testnet asset/network catalogue and disabled route records.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--enable-configured', action='store_true',
            help='Enable routes only when their testnet RPC, contract (if needed), and active sweep wallet pass validation.',
        )
        parser.add_argument(
            '--update-existing', action='store_true',
            help='Update route configuration from testnet environment variables for existing rows.',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        update_existing = options['update_existing']
        enable_configured = options['enable_configured']
        touched_routes = []

        for asset_id, (asset_name, chains) in ASSETS.items():
            asset, _ = CryptoAssets.objects.get_or_create(
                asset_id=asset_id, defaults={'name': asset_name},
            )
            for chain_id, chain_name, description in chains:
                CryptoAssetChains.objects.get_or_create(
                    asset=asset,
                    chain_id=chain_id,
                    defaults={'name': chain_name, 'description': description},
                )

        for asset, network, protocol, price_id, decimals, chain_id, suffix in ROUTES:
            defaults = {
                'protocol': protocol,
                'price_id': price_id,
                'token_decimals': int(_env(suffix, 'DECIMALS', str(decimals))),
                'chain_id': chain_id,
                'is_testnet': True,
                'rpc_url': _env(suffix, 'RPC_URL'),
                'explorer_url': _env(suffix, 'EXPLORER_URL'),
                'finality_blocks': int(_env(suffix, 'FINALITY_BLOCKS', '2')),
                'start_block': int(_env(suffix, 'START_BLOCK', '0')),
                'token_contract': _env(suffix, 'TOKEN_CONTRACT'),
                'enabled': False,
            }
            route = CryptoPaymentV1Route.objects.filter(asset=asset, network=network).first()
            if route and not route.is_testnet:
                raise CommandError(
                    f'{asset}/{network} already has a mainnet route. This command will not '
                    'convert or overwrite it; v1 currently supports one environment per asset/network.'
                )
            if route is None:
                route = CryptoPaymentV1Route.objects.create(asset=asset, network=network, **defaults)
            elif update_existing:
                for field, value in defaults.items():
                    setattr(route, field, value)
                route.save()
            touched_routes.append(route)

        if enable_configured:
            if not v1_wallet_seed_is_valid():
                raise CommandError(
                    'Set CRYPTO_PAYMENT_V1_HD_WALLET_SEED to a valid encrypted BIP-39 test wallet mnemonic before enabling routes.'
                )
            for route in touched_routes:
                if route.network in {'BSC', 'BASE'} and route.start_block <= 0:
                    raise CommandError(
                        f'{route.asset}/{route.network} requires a nonzero testnet START_BLOCK before enabling.'
                    )
                route.enabled = True
                route.save(update_fields=['enabled', 'updated_at'])
            valid_ids = {route.pk for route in get_enabled_v1_routes()}
            invalid = [f'{route.asset}/{route.network}' for route in touched_routes if route.pk not in valid_ids]
            if invalid:
                raise CommandError(
                    'Not enabling incomplete or invalid testnet routes: ' + ', '.join(invalid)
                    + '. Configure their CRYPTO_PAYMENT_V1_TESTNET_* values first.'
                )

        self.stdout.write(self.style.SUCCESS(
            f'Seeded {len(ASSETS)} assets, '
            f'{sum(len(chains) for _, chains in ASSETS.values())} asset/network catalogue pairs, '
            f'and {len(ROUTES)} v1 testnet routes.'
        ))
        if not enable_configured:
            self.stdout.write(
                'Routes remain disabled until testnet RPC URLs, contracts, and matching active '
                'CryptoLedgerSweepWallet entries are configured. Expired unpaid deposit wallets '
                'are kept in the database quarantine model. '
                'Disabled routes do not appear in checkout.'
            )
