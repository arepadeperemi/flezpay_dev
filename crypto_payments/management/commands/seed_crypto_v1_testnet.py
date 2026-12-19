"""Seed the v1 asset catalogue and testnet route placeholders safely."""
import os

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.models import CryptoAssets, CryptoAssetChains
from api.crypto.chain_config import ASSET_CHAINS, BLOCKCHAINS
from crypto_payments.models import CryptoPaymentV1Route
from crypto_payments.v1_services import get_enabled_v1_routes, v1_wallet_seed_is_valid


ASSETS = {
    'BTC': ('Bitcoin', [('BITCOIN', 'Bitcoin', 'Bitcoin testnet')]),
    'BNB': ('BNB', [('BSC', 'BNB Smart Chain', 'BNB Smart Chain testnet')]),
    'ETH': ('Ether', [('BASE', 'Base', 'Base Sepolia testnet')]),
    'SOL': ('Solana', [('SOL-DEVNET', 'Solana Devnet', 'Solana Devnet testnet')]),
    'TRX': ('TRON', [('TRON', 'TRON', 'TRON Nile testnet')]),
    'USDC': ('USDC', [
        (code, details['name'], f'Circle USDC {environment}')
        for environment, chains in BLOCKCHAINS.items()
        for code in chains
        for details in [ASSET_CHAINS['USDC'][code]]
    ]),
    'USDT': ('USDT', [
        ('BSC', 'BNB Smart Chain', 'BNB Smart Chain testnet'),
        ('TRON', 'TRON', 'TRON Nile testnet'),
        ('BASE-SEPOLIA', 'Base Sepolia', 'Base Sepolia testnet'),
        ('SOL-DEVNET', 'Solana Devnet', 'Solana Devnet'),
        ('MATIC-AMOY', 'Polygon Amoy', 'Polygon Amoy testnet'),
    ]),
}

ROUTES = [
    # asset, network, protocol, quote ID, decimals, EVM chain ID, env suffix
    ('BTC', 'BITCOIN', 'bitcoin', 'bitcoin', 8, None, 'BTC_BITCOIN'),
    ('BNB', 'BSC', 'evm_native', 'binancecoin', 18, 97, 'BNB_BSC'),
    ('ETH', 'BASE', 'evm_native', 'ethereum', 18, 84532, 'ETH_BASE'),
    ('SOL', 'SOL-DEVNET', 'solana_native', 'solana', 9, None, 'SOL_SOL_DEVNET'),
    ('TRX', 'TRON', 'tron_native', 'tron', 6, None, 'TRX_TRON'),
    ('USDT', 'BSC', 'erc20', 'tether', 18, 97, 'USDT_BSC'),
    ('USDT', 'TRON', 'trc20', 'tether', 6, None, 'USDT_TRON'),
    ('USDT', 'BASE-SEPOLIA', 'erc20', 'tether', 6, 84532, 'USDT_BASE_SEPOLIA'),
    ('USDT', 'SOL-DEVNET', 'solana_spl', 'tether', 6, None, 'USDT_SOL_DEVNET'),
    ('USDT', 'MATIC-AMOY', 'erc20', 'tether', 6, 80002, 'USDT_MATIC_AMOY'),
]

USDC_CHAIN_IDS = {
    'MATIC': 137, 'MATIC-AMOY': 80002,
    'ARB': 42161, 'ARB-SEPOLIA': 421614,
    'AVAX': 43114, 'AVAX-FUJI': 43113,
    'BASE': 8453, 'BASE-SEPOLIA': 84532,
    'SOL': None, 'SOL-DEVNET': None,
}
ROUTES.extend(
    ('USDC', code, 'circle_wallet', 'usd-coin', 6, USDC_CHAIN_IDS[code], f'USDC_{code}')
    for environment, chains in BLOCKCHAINS.items()
    for code in chains
)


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
            environment = (
                'testnet' if protocol != 'circle_wallet' or network in BLOCKCHAINS['testnet']
                else 'mainnet'
            )
            defaults = {
                'protocol': protocol,
                'price_id': price_id,
                'token_decimals': int(_env(suffix, 'DECIMALS', str(decimals))) if protocol != 'circle_wallet' else decimals,
                'chain_id': chain_id,
                'is_testnet': environment == 'testnet',
                'rpc_url': _env(suffix, 'RPC_URL') if protocol != 'circle_wallet' else '',
                'explorer_url': _env(suffix, 'EXPLORER_URL') if protocol != 'circle_wallet' else '',
                'finality_blocks': int(_env(suffix, 'FINALITY_BLOCKS', '2')) if protocol != 'circle_wallet' else 1,
                'start_block': int(_env(suffix, 'START_BLOCK', '0')) if protocol != 'circle_wallet' else 0,
                'token_contract': _env(suffix, 'TOKEN_CONTRACT') if protocol != 'circle_wallet' else '',
                'enabled': False,
            }
            route = CryptoPaymentV1Route.objects.filter(asset=asset, network=network).first()
            if route and route.is_testnet != (environment == 'testnet'):
                raise CommandError(
                    f'{asset}/{network} already exists for a different network environment. '
                    'This command will not overwrite it.'
                )
            if route is None:
                route = CryptoPaymentV1Route.objects.create(asset=asset, network=network, **defaults)
            elif update_existing:
                for field, value in defaults.items():
                    setattr(route, field, value)
                route.save()
            touched_routes.append(route)

        if enable_configured:
            if any(route.protocol != 'circle_wallet' for route in touched_routes) and not v1_wallet_seed_is_valid():
                raise CommandError(
                    'Set CRYPTO_PAYMENT_V1_HD_WALLET_SEED to a valid encrypted BIP-39 test wallet mnemonic before enabling routes.'
                )
            for route in touched_routes:
                if not route.is_testnet:
                    continue
                if route.protocol in {'evm_native', 'erc20'} and route.start_block <= 0:
                    raise CommandError(
                        f'{route.asset}/{route.network} requires a nonzero testnet START_BLOCK before enabling.'
                    )
                route.enabled = True
                route.save(update_fields=['enabled', 'updated_at'])
            valid_ids = {route.pk for route in get_enabled_v1_routes()}
            invalid = [f'{route.asset}/{route.network}' for route in touched_routes if route.is_testnet and route.pk not in valid_ids]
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
                'Routes remain disabled until their provider settings and matching active '
                'CryptoLedgerSweepWallet entries are configured. Circle USDC wallets are created via the Circle API. Expired unpaid deposit wallets '
                'are kept in the database quarantine model. '
                'Disabled routes do not appear in checkout.'
            )
