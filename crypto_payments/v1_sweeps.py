"""Locally signed, retry-safe sweep operations for non-Circle v1 routes."""

import base64
import hashlib
import json
import os
import struct
from decimal import Decimal

import requests

from api.external.encryption import Encryption
from crypto_payments.models import CryptoPaymentV1Sweep


TRANSFER_TOPIC = '0xddf252ad1be2c89b69c2b068fc378da952ba7f163c4a11628f55a4df523b3ef'
TRON_DEFAULT_TOKEN_FEE_LIMIT_SUN = 60_000_000
TRON_DEFAULT_TOKEN_FUND_SUN = 60_000_000
TRON_DEFAULT_NATIVE_FEE_BUFFER_SUN = 1_000_000
BTC_DUST_SATS = 546


def _rpc(url, method, params):
    response = requests.post(
        url, json={'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}, timeout=20,
    )
    response.raise_for_status()
    data = response.json()
    if data.get('error') or 'result' not in data:
        raise RuntimeError(f'{method} failed on {urlparse_host(url)}.')
    return data['result']


def urlparse_host(url):
    from urllib.parse import urlparse

    return urlparse(url).hostname or 'the configured RPC'


def _route_env(route, name, default=''):
    environment = 'TESTNET' if route.is_testnet else 'MAINNET'
    asset = route.asset.strip().upper()
    network = route.network.strip().upper().replace('-', '_')
    return os.getenv(f'CRYPTO_PAYMENT_V1_{environment}_{asset}_{network}_{name}', default).strip()


def _key_text(session):
    if not session.private_key_encrypted:
        raise RuntimeError('The encrypted payment wallet key is missing.')
    value = Encryption().decrypt(bytes(session.private_key_encrypted))
    if not value:
        raise RuntimeError('The payment wallet key could not be decrypted.')
    return value


def _gas_payer_key(route):
    network = route.network.strip().upper().replace('-', '_')
    asset = route.asset.strip().upper()
    environment = 'TESTNET' if route.is_testnet else 'MAINNET'
    names = (
        f'CRYPTO_PAYMENT_V1_{environment}_{asset}_{network}_GAS_PAYER_PRIVATE_KEY',
        f'CRYPTO_PAYMENT_V1_{environment}_{network}_GAS_PAYER_PRIVATE_KEY',
    )
    for name in names:
        value = os.getenv(name, '').strip()
        if value and not value.startswith('REPLACE_'):
            return value
    raise RuntimeError(f'Configure a funded gas payer key for {route.asset}/{route.network}.')


def route_sweep_signer_error(route):
    """Return an operator-safe reason when a token fee payer is unavailable."""
    configured_key = ''
    try:
        if route.protocol == 'erc20':
            configured_key = _gas_payer_key(route)
            _evm_account(configured_key)
        elif route.protocol == 'trc20':
            from tronpy.keys import PrivateKey

            configured_key = _gas_payer_key(route)
            PrivateKey(bytes.fromhex(configured_key.removeprefix('0x')))
            fee_limit = int(_route_env(route, 'FEE_LIMIT_SUN', str(TRON_DEFAULT_TOKEN_FEE_LIMIT_SUN)))
            gas_fund = int(_route_env(route, 'GAS_FUND_SUN', str(TRON_DEFAULT_TOKEN_FUND_SUN)))
            if fee_limit <= 0 or gas_fund <= 0:
                return 'The TRON gas fund and fee limit must both be positive.'
        elif route.protocol == 'solana_spl':
            configured_key = _gas_payer_key(route)
            _solana_keypair(configured_key)
        if route.protocol not in {
            'bitcoin', 'evm_native', 'erc20', 'tron_native', 'trc20',
            'solana_native', 'solana_spl',
        }:
            return f'No sweep signer is available for {route.protocol}.'
        return ''
    except Exception:
        if route.protocol in {'erc20', 'trc20', 'solana_spl'} and not configured_key:
            return f'Configure a funded gas payer private key for {route.asset}/{route.network}.'
        return 'The configured sweep fee payer or fee settings are invalid.'


def route_sweep_signer_ready(route):
    """Fail closed at route enable time when a token sweep cannot pay fees."""
    return not route_sweep_signer_error(route)


def route_sweep_destination_ready(route, address):
    if route.protocol != 'bitcoin':
        return True
    try:
        _script, hrp = _bech32_script(address)
        return hrp == ('tb' if route.is_testnet else 'bc')
    except Exception:
        return False


def _store_signed(sweep, stage, txid, signed_payload):
    sweep.operation_stage = stage
    sweep.provider_transaction_id = str(txid)
    sweep.signed_transaction_encrypted = Encryption().encrypt(signed_payload)
    sweep.status = CryptoPaymentV1Sweep.STATUS_SUBMITTED
    sweep.last_error = ''
    sweep.save(update_fields=[
        'operation_stage', 'provider_transaction_id', 'signed_transaction_encrypted',
        'status', 'last_error', 'updated_at',
    ])


def _read_signed(sweep):
    if not sweep.signed_transaction_encrypted:
        raise RuntimeError('The encrypted signed transaction is missing.')
    value = Encryption().decrypt(bytes(sweep.signed_transaction_encrypted))
    if not value:
        raise RuntimeError('The signed transaction could not be decrypted.')
    return value


def _evm_account(private_key):
    from eth_account import Account

    try:
        return Account.from_key(private_key)
    except Exception as exc:
        raise RuntimeError('The configured EVM signer key is invalid.') from exc


def _evm_raw_and_hash(account, transaction):
    signed = account.sign_transaction(transaction)
    raw = bytes(signed.raw_transaction)
    return raw.hex(), '0x' + bytes(signed.hash).hex()


def _build_evm(sweep):
    route = sweep.transfer.route
    session = sweep.transfer.payment
    if not session:
        raise RuntimeError('The payment wallet record is missing.')
    source = _evm_account(_key_text(session))
    sender = source.address
    if sender.lower() != session.deposit_address.lower():
        raise RuntimeError('The signing key does not match the deposit address.')
    chain_id = int(route.chain_id)
    live_chain = int(_rpc(route.rpc_url, 'eth_chainId', []), 16)
    if live_chain != chain_id:
        raise RuntimeError('The sweep RPC chain ID does not match the route.')
    nonce = int(_rpc(route.rpc_url, 'eth_getTransactionCount', [sender, 'pending']), 16)
    gas_price = int(_rpc(route.rpc_url, 'eth_gasPrice', []), 16)

    if route.protocol == 'evm_native':
        balance = int(_rpc(route.rpc_url, 'eth_getBalance', [sender, 'latest']), 16)
        gross = min(balance, int(sweep.transfer.amount_raw))
        gas = 21_000
        fee = gas * gas_price
        value = gross - fee
        if value <= 0:
            raise RuntimeError('The native deposit is too small to cover its sweep gas fee.')
        raw, txid = _evm_raw_and_hash(source, {
            'chainId': chain_id, 'nonce': nonce, 'to': sweep.destination_address,
            'value': value, 'gas': gas, 'gasPrice': gas_price,
        })
        return 'evm_native', txid, raw

    token_address = route.token_contract
    amount = int(sweep.transfer.amount_raw)
    data = '0xa9059cbb' + sweep.destination_address[2:].lower().rjust(64, '0') + hex(amount)[2:].rjust(64, '0')
    balance_data = '0x70a08231' + sender[2:].lower().rjust(64, '0')
    token_balance = int(_rpc(route.rpc_url, 'eth_call', [
        {'to': token_address, 'data': balance_data}, 'latest',
    ]), 16)
    if token_balance < amount:
        raise RuntimeError('The deposit wallet token balance is lower than the verified transfer amount.')
    try:
        gas = int(_rpc(route.rpc_url, 'eth_estimateGas', [{
            'from': sender, 'to': token_address, 'data': data,
        }]), 16)
    except Exception:
        gas = 100_000
    gas = max(gas, 65_000)
    fee = (gas * gas_price * 125 + 99) // 100
    native_balance = int(_rpc(route.rpc_url, 'eth_getBalance', [sender, 'latest']), 16)
    if native_balance < fee:
        payer = _evm_account(_gas_payer_key(route))
        payer_nonce = int(_rpc(route.rpc_url, 'eth_getTransactionCount', [payer.address, 'pending']), 16)
        payer_balance = int(_rpc(route.rpc_url, 'eth_getBalance', [payer.address, 'latest']), 16)
        fund_value = fee - native_balance
        payer_fee = 21_000 * gas_price
        if payer_balance < fund_value + payer_fee:
            raise RuntimeError('The configured EVM gas payer does not have enough native gas balance.')
        raw, txid = _evm_raw_and_hash(payer, {
            'chainId': chain_id, 'nonce': payer_nonce, 'to': sender,
            'value': fund_value, 'gas': 21_000, 'gasPrice': gas_price,
        })
        return 'evm_gas_funding', txid, raw

    raw, txid = _evm_raw_and_hash(source, {
        'chainId': chain_id, 'nonce': nonce, 'to': token_address,
        'value': 0, 'gas': gas, 'gasPrice': gas_price, 'data': data,
    })
    return 'evm_erc20', txid, raw


def _broadcast_evm(sweep, signed_payload):
    route = sweep.transfer.route
    result = _rpc(route.rpc_url, 'eth_sendRawTransaction', ['0x' + signed_payload.removeprefix('0x')])
    if str(result).lower() != sweep.provider_transaction_id.lower():
        raise RuntimeError('The RPC returned a different EVM transaction hash.')


def _base58_decode(value):
    alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    number = 0
    for char in value:
        number = number * 58 + alphabet.index(char)
    raw = number.to_bytes((number.bit_length() + 7) // 8, 'big') if number else b''
    return b'\x00' * (len(value) - len(value.lstrip('1'))) + raw


def _solana_keypair(value):
    import json
    from solders.keypair import Keypair

    text = value.strip()
    try:
        if text.startswith('['):
            return Keypair.from_bytes(bytes(json.loads(text)))
        return Keypair.from_base58_string(text)
    except Exception as exc:
        raise RuntimeError('The configured Solana fee payer key is invalid.') from exc


def _solana_instructions(route, sweep, source_keypair, fee_payer, amount):
    from solders.instruction import AccountMeta, Instruction
    from solders.pubkey import Pubkey
    from solders.system_program import ID as SYSTEM_PROGRAM_ID
    from api.crypto.solana import ASSOCIATED_TOKEN_PROGRAM_ID, TOKEN_PROGRAM_ID, get_associated_token_address, rpc_call

    destination = str(sweep.destination_address)
    if route.protocol == 'solana_native':
        from solders.system_program import TransferParams, transfer

        return [transfer(TransferParams(
            from_pubkey=source_keypair.pubkey(),
            to_pubkey=Pubkey.from_string(destination),
            lamports=amount,
        ))]

    mint = Pubkey.from_string(route.token_contract)
    source_owner = source_keypair.pubkey()
    source_ata = Pubkey.from_string(sweep.transfer.payment.deposit_address)
    destination_ata = Pubkey.from_string(destination)
    dest_info = rpc_call(route.rpc_url, 'getAccountInfo', [destination, {'encoding': 'base64', 'commitment': 'confirmed'}])
    instructions = []
    if not (dest_info or {}).get('value'):
        owner = _solana_sweep_owner(route)
        expected_ata = get_associated_token_address(owner, str(mint))
        if expected_ata != destination:
            raise RuntimeError('The configured destination is not the mint-associated treasury token account.')
        instructions.append(Instruction(
            ASSOCIATED_TOKEN_PROGRAM_ID,
            b'\x01',
            [
                AccountMeta(fee_payer.pubkey(), True, True),
                AccountMeta(destination_ata, False, True),
                AccountMeta(Pubkey.from_string(owner), False, False),
                AccountMeta(mint, False, False),
                AccountMeta(SYSTEM_PROGRAM_ID, False, False),
                AccountMeta(TOKEN_PROGRAM_ID, False, False),
            ],
        ))
    data = b'\x0c' + int(amount).to_bytes(8, 'little') + bytes([int(route.token_decimals)])
    instructions.append(Instruction(
        TOKEN_PROGRAM_ID,
        data,
        [
            AccountMeta(source_ata, False, True),
            AccountMeta(mint, False, False),
            AccountMeta(destination_ata, False, True),
            AccountMeta(source_owner, True, False),
        ],
    ))
    return instructions


def _solana_sweep_owner(route):
    from api.crypto.wallet_generation import _decrypt_field
    from api.models import CryptoLedgerSweepWallet

    from crypto_payments.v1_services import _canonical_network
    rows = [w for w in CryptoLedgerSweepWallet.objects.filter(asset__iexact=route.asset, is_active=True)
            if _canonical_network(w.asset_chain) == _canonical_network(route.network)]
    if len(rows) != 1:
        raise RuntimeError('Exactly one active Solana treasury sweep wallet is required.')
    return _decrypt_field(Encryption(), rows[0].public_key).strip()


def _build_solana(sweep):
    from solders.hash import Hash
    from solders.message import MessageV0
    from solders.transaction import VersionedTransaction
    from api.crypto.solana import rpc_call

    route = sweep.transfer.route
    session = sweep.transfer.payment
    try:
        source_keypair = __import__('solders.keypair', fromlist=['Keypair']).Keypair.from_bytes(
            bytes.fromhex(_key_text(session))
        )
    except Exception as exc:
        raise RuntimeError('The encrypted Solana deposit key is invalid.') from exc
    if route.protocol == 'solana_native':
        if str(source_keypair.pubkey()) != session.deposit_address:
            raise RuntimeError('The signing key does not match the Solana deposit address.')
    if route.protocol == 'solana_spl':
        from api.crypto.solana import get_associated_token_address

        if get_associated_token_address(str(source_keypair.pubkey()), route.token_contract) != session.deposit_address:
            raise RuntimeError('The signing key does not control the deposit token account.')
        owner = _solana_sweep_owner(route)
        fee_payer = _solana_keypair(_gas_payer_key(route))
    else:
        fee_payer = source_keypair
        owner = ''
    amount = int(sweep.transfer.amount_raw)
    blockhash_result = rpc_call(route.rpc_url, 'getLatestBlockhash', [{'commitment': 'confirmed'}])
    blockhash = Hash.from_string(blockhash_result['value']['blockhash'])
    instructions = _solana_instructions(route, sweep, source_keypair, fee_payer, amount)
    message = MessageV0.try_compile(fee_payer.pubkey(), instructions, [], blockhash)
    fee_result = rpc_call(route.rpc_url, 'getFeeForMessage', [
        base64.b64encode(bytes(message)).decode('ascii'), {'commitment': 'confirmed'},
    ])
    fee = int((fee_result or {}).get('value') or 0)
    payer_balance = int((rpc_call(route.rpc_url, 'getBalance', [
        str(fee_payer.pubkey()), {'commitment': 'confirmed'},
    ]) or {}).get('value') or 0)
    required_balance = fee
    if route.protocol == 'solana_spl':
        destination_info = rpc_call(route.rpc_url, 'getAccountInfo', [
            sweep.destination_address, {'encoding': 'base64', 'commitment': 'confirmed'},
        ])
        if not (destination_info or {}).get('value'):
            required_balance += int(rpc_call(route.rpc_url, 'getMinimumBalanceForRentExemption', [165]))
    if payer_balance < required_balance:
        raise RuntimeError('The Solana sweep fee payer does not have enough SOL for fees and token-account rent.')
    if route.protocol == 'solana_native':
        amount -= fee
        if amount <= 0:
            raise RuntimeError('The SOL deposit is too small to cover its network fee.')
        instructions = _solana_instructions(route, sweep, source_keypair, fee_payer, amount)
        message = MessageV0.try_compile(fee_payer.pubkey(), instructions, [], blockhash)
    elif int(sweep.transfer.amount_raw) <= 0:
        raise RuntimeError('The SPL token amount must be positive.')
    if route.protocol == 'solana_spl':
        from api.crypto.solana import rpc_call

        balance = rpc_call(route.rpc_url, 'getTokenAccountBalance', [
            session.deposit_address, {'commitment': 'confirmed'},
        ])
        if int(((balance or {}).get('value') or {}).get('amount') or 0) < amount:
            raise RuntimeError('The Solana token account balance is lower than the verified transfer amount.')
    signers = [fee_payer] if fee_payer.pubkey() == source_keypair.pubkey() else [fee_payer, source_keypair]
    signed = VersionedTransaction(message, signers)
    signature = str(signed.signatures[0])
    durable_payload = json.dumps({
        'transaction': base64.b64encode(bytes(signed)).decode('ascii'),
        'last_valid_block_height': int(blockhash_result['value']['lastValidBlockHeight']),
    }, separators=(',', ':'))
    return ('sol_native' if route.protocol == 'solana_native' else 'sol_spl', signature, durable_payload)


def _broadcast_solana(sweep, payload):
    from api.crypto.solana import rpc_call

    transaction = json.loads(payload)['transaction']
    signature = rpc_call(sweep.transfer.route.rpc_url, 'sendTransaction', [
        transaction, {'encoding': 'base64', 'preflightCommitment': 'confirmed', 'maxRetries': 3},
    ])
    if str(signature) != sweep.provider_transaction_id:
        raise RuntimeError('The Solana RPC returned a different transaction signature.')


def _tron_client(route):
    from tronpy import Tron
    from tronpy.providers import HTTPProvider

    api_key = os.getenv('TRONGRID_API_KEY', '').strip()
    provider = HTTPProvider(endpoint_uri=route.rpc_url.rstrip('/'), api_key=api_key or None)
    network = 'nile' if route.is_testnet else 'mainnet'
    return Tron(provider=provider, network=network)


def _build_tron(sweep):
    from tronpy.keys import PrivateKey

    route = sweep.transfer.route
    session = sweep.transfer.payment
    try:
        private_key = PrivateKey(bytes.fromhex(_key_text(session)))
    except Exception as exc:
        raise RuntimeError('The encrypted TRON deposit key is invalid.') from exc
    source = private_key.public_key.to_base58check_address()
    if source != session.deposit_address:
        raise RuntimeError('The signing key does not match the TRON deposit address.')
    client = _tron_client(route)
    if route.protocol == 'tron_native':
        buffer_sun = int(_route_env(route, 'NATIVE_FEE_BUFFER_SUN', str(TRON_DEFAULT_NATIVE_FEE_BUFFER_SUN)))
        amount = min(int(sweep.transfer.amount_raw), int(client.get_account(source).get('balance') or 0)) - buffer_sun
        if amount <= 0:
            raise RuntimeError('The TRX deposit is too small after reserving its network fee.')
        tx = client.trx.transfer(source, sweep.destination_address, amount).build().sign(private_key)
        return 'tron_native', tx.txid, json.dumps(tx.to_json(), separators=(',', ':'))

    if route.protocol != 'trc20':
        raise RuntimeError(f'Unsupported TRON sweep protocol {route.protocol}.')
    amount = int(sweep.transfer.amount_raw)
    try:
        token_balance = int(client.get_contract(route.token_contract).functions.balanceOf(source))
    except Exception as exc:
        raise RuntimeError('Could not read the verified TRC-20 token balance.') from exc
    if token_balance < amount:
        raise RuntimeError('The deposit wallet TRC-20 balance is lower than the verified transfer amount.')
    native_balance = int(client.get_account(source).get('balance') or 0)
    fund_sun = int(_route_env(route, 'GAS_FUND_SUN', str(TRON_DEFAULT_TOKEN_FUND_SUN)))
    if native_balance < fund_sun // 4:
        try:
            payer = PrivateKey(bytes.fromhex(_gas_payer_key(route).removeprefix('0x')))
        except Exception as exc:
            raise RuntimeError('The configured TRON gas payer key is invalid.') from exc
        payer_address = payer.public_key.to_base58check_address()
        funding = client.trx.transfer(payer_address, source, fund_sun).build().sign(payer)
        return 'tron_gas_funding', funding.txid, json.dumps(funding.to_json(), separators=(',', ':'))
    fee_limit = int(_route_env(route, 'FEE_LIMIT_SUN', str(TRON_DEFAULT_TOKEN_FEE_LIMIT_SUN)))
    contract = client.get_contract(route.token_contract)
    tx = contract.functions.transfer(sweep.destination_address, amount).with_owner(source).fee_limit(fee_limit).build().sign(private_key)
    return 'tron_trc20', tx.txid, json.dumps(tx.to_json(), separators=(',', ':'))


def _broadcast_tron(sweep, payload):
    route = sweep.transfer.route
    response = requests.post(
        route.rpc_url.rstrip('/') + '/wallet/broadcasttransaction',
        json=json.loads(payload),
        headers={'TRON-PRO-API-KEY': os.getenv('TRONGRID_API_KEY', '').strip()} if os.getenv('TRONGRID_API_KEY') else {},
        timeout=20,
    )
    response.raise_for_status()
    result = response.json()
    returned = result.get('txid') or result.get('transaction', {}).get('txID') or ''
    if not result.get('result') and str(returned).lower() != sweep.provider_transaction_id.lower():
        raise RuntimeError(f'TRON rejected the signed sweep transaction: {result.get("code", "unknown error")}')


def _compact_size(value):
    value = int(value)
    if value < 0xfd:
        return bytes([value])
    if value <= 0xffff:
        return b'\xfd' + struct.pack('<H', value)
    if value <= 0xffffffff:
        return b'\xfe' + struct.pack('<I', value)
    return b'\xff' + struct.pack('<Q', value)


def _sha256d(value):
    return hashlib.sha256(hashlib.sha256(value).digest()).digest()


def _hash160(value):
    from Crypto.Hash import RIPEMD160

    return RIPEMD160.new(hashlib.sha256(value).digest()).digest()


def _bech32_script(address):
    alphabet = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l'
    if not isinstance(address, str) or address.lower() != address or '1' not in address:
        raise RuntimeError('Only lowercase native SegWit Bitcoin sweep addresses are supported.')
    hrp, encoded = address.rsplit('1', 1)
    values = [alphabet.index(char) for char in encoded]
    expanded = [ord(char) >> 5 for char in hrp] + [0] + [ord(char) & 31 for char in hrp]
    polymod = 1
    generators = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    for value in expanded + values:
        top = polymod >> 25
        polymod = ((polymod & 0x1FFFFFF) << 5) ^ value
        for idx, generator in enumerate(generators):
            if (top >> idx) & 1:
                polymod ^= generator
    if polymod != 1:
        raise RuntimeError('The configured Bitcoin destination has an invalid Bech32 checksum.')
    data = values[:-6]
    if not data or data[0] != 0:
        raise RuntimeError('Only P2WPKH Bitcoin sweep addresses are supported.')
    acc = bits = 0
    program = bytearray()
    for value in data[1:]:
        acc = (acc << 5) | value
        bits += 5
        if bits >= 8:
            bits -= 8
            program.append((acc >> bits) & 0xff)
    if len(program) != 20:
        raise RuntimeError('The configured Bitcoin sweep address is not P2WPKH.')
    return b'\x00\x14' + bytes(program), hrp


def _btc_varbytes(value):
    return _compact_size(len(value)) + value


def _build_bitcoin(sweep):
    from coincurve import PrivateKey

    route = sweep.transfer.route
    session = sweep.transfer.payment
    private = PrivateKey(bytes.fromhex(_key_text(session)))
    public = private.public_key.format(compressed=True)
    from api.crypto.bitcoin_keys import _p2wpkh_address
    hrp = 'tb' if route.is_testnet else 'bc'
    if _p2wpkh_address(public, hrp) != session.deposit_address:
        raise RuntimeError('The signing key does not match the Bitcoin deposit address.')
    destination_script, dest_hrp = _bech32_script(sweep.destination_address)
    if dest_hrp != hrp:
        raise RuntimeError('The Bitcoin sweep destination is for the wrong network.')
    base = route.rpc_url.rstrip('/')
    response = requests.get(f'{base}/address/{session.deposit_address}/utxo', timeout=20)
    response.raise_for_status()
    utxos = [u for u in response.json() if (u.get('status') or {}).get('confirmed')]
    utxos.sort(key=lambda u: int(u.get('value') or 0), reverse=True)
    if not utxos:
        raise RuntimeError('No confirmed Bitcoin outputs are available to sweep.')
    fee_response = requests.get(f'{base}/v1/fees/recommended', timeout=15)
    fee_response.raise_for_status()
    fee_rate = max(1, int(fee_response.json().get('halfHourFee') or 2))
    fee_rate = min(fee_rate, int(os.getenv('CRYPTO_PAYMENT_V1_BTC_MAX_FEE_RATE', '100')))
    target = int(sweep.transfer.amount_raw)
    selected = []
    total = 0
    for utxo in utxos:
        selected.append(utxo)
        total += int(utxo.get('value') or 0)
        estimated_vbytes = 10 + 68 * len(selected) + 62
        fee = fee_rate * estimated_vbytes
        if total >= target + fee:
            break
    estimated_vbytes = 10 + 68 * len(selected) + 62
    fee = fee_rate * estimated_vbytes
    if total < target + fee:
        if total <= fee + BTC_DUST_SATS:
            raise RuntimeError('Confirmed Bitcoin funds do not cover a viable sweep output and fee.')
        send_amount = total - fee
        change_amount = 0
    else:
        send_amount = target
        change_amount = total - target - fee
        if change_amount < BTC_DUST_SATS:
            fee += change_amount
            change_amount = 0
    outputs = [(send_amount, destination_script)]
    if change_amount:
        source_script, _ = _bech32_script(session.deposit_address)
        outputs.append((change_amount, source_script))
    outpoints = [bytes.fromhex(u['txid'])[::-1] + struct.pack('<I', int(u['vout'])) for u in selected]
    sequences = [struct.pack('<I', 0xffffffff) for _ in selected]
    serialized_outputs = b''.join(
        struct.pack('<Q', value) + _btc_varbytes(script) for value, script in outputs
    )
    hash_prevouts = _sha256d(b''.join(outpoints))
    hash_sequence = _sha256d(b''.join(sequences))
    hash_outputs = _sha256d(serialized_outputs)
    witness_program = _hash160(public)
    script_code = b'\x76\xa9\x14' + witness_program + b'\x88\xac'
    signed_inputs = []
    for index, (utxo, outpoint, sequence) in enumerate(zip(selected, outpoints, sequences)):
        preimage = (
            struct.pack('<I', 2) + hash_prevouts + hash_sequence + outpoint +
            _btc_varbytes(script_code) + struct.pack('<Q', int(utxo['value'])) +
            sequence + hash_outputs + struct.pack('<I', 0) + struct.pack('<I', 1)
        )
        signature = private.sign(_sha256d(preimage), hasher=None) + b'\x01'
        signed_inputs.append((signature, public))
    tx_without_witness = (
        struct.pack('<I', 2) + _compact_size(len(selected)) +
        b''.join(outpoint + b'\x00' + sequence for outpoint, sequence in zip(outpoints, sequences)) +
        _compact_size(len(outputs)) + serialized_outputs + struct.pack('<I', 0)
    )
    raw = (
        struct.pack('<I', 2) + b'\x00\x01' + _compact_size(len(selected)) +
        b''.join(outpoint + b'\x00' + sequence for outpoint, sequence in zip(outpoints, sequences)) +
        _compact_size(len(outputs)) + serialized_outputs +
        b''.join(b'\x02' + _btc_varbytes(sig) + _btc_varbytes(pub) for sig, pub in signed_inputs) +
        struct.pack('<I', 0)
    )
    txid = _sha256d(tx_without_witness)[::-1].hex()
    return 'bitcoin', txid, raw.hex()


def build_signed_operation(sweep):
    route = sweep.transfer.route
    if route.protocol in {'evm_native', 'erc20'}:
        return _build_evm(sweep)
    if route.protocol in {'solana_native', 'solana_spl'}:
        return _build_solana(sweep)
    if route.protocol in {'tron_native', 'trc20'}:
        return _build_tron(sweep)
    if route.protocol == 'bitcoin':
        return _build_bitcoin(sweep)
    raise RuntimeError(f'No local signer is available for {route.protocol}.')


def broadcast_signed_operation(sweep):
    payload = _read_signed(sweep)
    route = sweep.transfer.route
    if route.protocol in {'evm_native', 'erc20'}:
        return _broadcast_evm(sweep, payload)
    if route.protocol in {'solana_native', 'solana_spl'}:
        return _broadcast_solana(sweep, payload)
    if route.protocol in {'tron_native', 'trc20'}:
        return _broadcast_tron(sweep, payload)
    if route.protocol == 'bitcoin':
        response = requests.post(route.rpc_url.rstrip('/') + '/tx', data=payload, headers={'Content-Type': 'text/plain'}, timeout=20)
        response.raise_for_status()
        if response.text.strip().lower() != sweep.provider_transaction_id.lower():
            raise RuntimeError('The Bitcoin API returned a different transaction hash.')
        return response.text.strip()
    raise RuntimeError(f'No broadcaster is available for {route.protocol}.')


def submit_non_circle_sweep(sweep):
    stage, txid, signed_payload = build_signed_operation(sweep)
    _store_signed(sweep, stage, txid, signed_payload)
    broadcast_signed_operation(sweep)
    return txid


def _reset_for_next_stage(sweep):
    sweep.status = CryptoPaymentV1Sweep.STATUS_QUEUED
    sweep.operation_stage = ''
    sweep.provider_transaction_id = ''
    sweep.signed_transaction_encrypted = None
    sweep.last_error = ''
    sweep.save(update_fields=[
        'status', 'operation_stage', 'provider_transaction_id',
        'signed_transaction_encrypted', 'last_error', 'updated_at',
    ])


def _complete(sweep, txid):
    from crypto_payments.v1_services import complete_v1_sweep

    sweep.signed_transaction_encrypted = None
    sweep.operation_stage = ''
    sweep.save(update_fields=['signed_transaction_encrypted', 'operation_stage', 'updated_at'])
    complete_v1_sweep(sweep.pk, txid)


def _reconcile_evm(sweep):
    route = sweep.transfer.route
    txid = sweep.provider_transaction_id
    receipt = _rpc(route.rpc_url, 'eth_getTransactionReceipt', [txid])
    if not receipt:
        try:
            broadcast_signed_operation(sweep)
        except Exception:
            pass
        return 'waiting'
    if int(receipt.get('status', '0x0'), 16) != 1:
        sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
        sweep.last_error = 'The EVM sweep transaction reverted on chain.'
        sweep.save(update_fields=['status', 'last_error', 'updated_at'])
        return 'failed'
    latest = int(_rpc(route.rpc_url, 'eth_blockNumber', []), 16)
    block_number = int(receipt.get('blockNumber', '0x0'), 16)
    if latest - block_number + 1 < route.finality_blocks:
        return 'waiting'
    stage = sweep.operation_stage
    if stage == 'evm_gas_funding':
        funding_tx = _rpc(route.rpc_url, 'eth_getTransactionByHash', [txid])
        if not funding_tx or str(funding_tx.get('to') or '').lower() != sweep.transfer.payment.deposit_address.lower():
            sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
            sweep.last_error = 'The finalized gas funding transaction did not fund the payment wallet.'
            sweep.save(update_fields=['status', 'last_error', 'updated_at'])
            return 'failed'
        _reset_for_next_stage(sweep)
        return 'advanced'
    tx = _rpc(route.rpc_url, 'eth_getTransactionByHash', [txid])
    if not tx:
        return 'waiting'
    destination = str(tx.get('to') or '').lower()
    if stage == 'evm_native':
        valid = (
            str(tx.get('from') or '').lower() == sweep.transfer.payment.deposit_address.lower()
            and destination == sweep.destination_address.lower()
            and int(tx.get('value', '0x0'), 16) > 0
        )
    else:
        valid = (
            str(tx.get('from') or '').lower() == sweep.transfer.payment.deposit_address.lower()
            and destination == route.token_contract.lower()
        )
        log_ok = any(
            str(log.get('address') or '').lower() == route.token_contract.lower()
            and len(log.get('topics') or []) >= 3
            and str(log['topics'][0]).lower() == TRANSFER_TOPIC
            and ('0x' + str(log['topics'][1])[-40:]).lower() == sweep.transfer.payment.deposit_address.lower()
            and ('0x' + str(log['topics'][2])[-40:]).lower() == sweep.destination_address.lower()
            and int(log.get('data') or '0x0', 16) >= int(sweep.transfer.amount_raw)
            for log in receipt.get('logs') or []
        )
        valid = valid and log_ok
    if not valid:
        sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
        sweep.last_error = 'The finalized EVM transaction did not prove the expected treasury transfer.'
        sweep.save(update_fields=['status', 'last_error', 'updated_at'])
        return 'failed'
    _complete(sweep, txid)
    return 'completed'


def _reconcile_solana(sweep):
    from api.crypto.solana import rpc_call

    route = sweep.transfer.route
    signature = sweep.provider_transaction_id
    result = rpc_call(route.rpc_url, 'getSignatureStatuses', [
        [signature], {'searchTransactionHistory': True},
    ])
    status_info = ((result or {}).get('value') or [None])[0]
    if not status_info:
        payload = json.loads(_read_signed(sweep))
        latest_height = int(rpc_call(route.rpc_url, 'getBlockHeight', [{'commitment': 'confirmed'}]))
        if latest_height > int(payload['last_valid_block_height']):
            # The signature was never observed before its blockhash expired;
            # clear it and let the queue build a fresh transaction.
            _reset_for_next_stage(sweep)
            return 'advanced'
        try:
            broadcast_signed_operation(sweep)
        except Exception:
            pass
        return 'waiting'
    if status_info.get('err'):
        sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
        sweep.last_error = 'The Solana sweep transaction failed on chain.'
        sweep.save(update_fields=['status', 'last_error', 'updated_at'])
        return 'failed'
    if status_info.get('confirmationStatus') != 'finalized':
        return 'waiting'
    tx = rpc_call(route.rpc_url, 'getTransaction', [
        signature, {'encoding': 'jsonParsed', 'commitment': 'finalized', 'maxSupportedTransactionVersion': 0},
    ])
    if not tx or (tx.get('meta') or {}).get('err'):
        return 'waiting'
    message = (tx.get('transaction') or {}).get('message') or {}
    instructions = list(message.get('instructions') or [])
    for inner in (tx.get('meta') or {}).get('innerInstructions') or []:
        instructions.extend(inner.get('instructions') or [])
    route_protocol = sweep.transfer.route.protocol
    if route_protocol == 'solana_native':
        verified = any(
            str(item.get('program') or '').lower() == 'system'
            and str((item.get('parsed') or {}).get('type') or '').lower() == 'transfer'
            and str(((item.get('parsed') or {}).get('info') or {}).get('destination') or '') == sweep.destination_address
            and int(((item.get('parsed') or {}).get('info') or {}).get('lamports') or 0) > 0
            for item in instructions
        )
    else:
        verified = any(
            str((item.get('parsed') or {}).get('type') or '').lower() in {'transferchecked', 'transfer'}
            and str(((item.get('parsed') or {}).get('info') or {}).get('destination') or '') == sweep.destination_address
            and str(((item.get('parsed') or {}).get('info') or {}).get('mint') or route.token_contract) == route.token_contract
            and int((((item.get('parsed') or {}).get('info') or {}).get('tokenAmount') or {}).get('amount') or
                    ((item.get('parsed') or {}).get('info') or {}).get('amount') or 0) >= int(sweep.transfer.amount_raw)
            for item in instructions
        )
    if not verified:
        sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
        sweep.last_error = 'The finalized Solana transaction did not prove the expected treasury transfer.'
        sweep.save(update_fields=['status', 'last_error', 'updated_at'])
        return 'failed'
    _complete(sweep, signature)
    return 'completed'


def _tron_transaction(route, txid):
    base = route.rpc_url.rstrip('/')
    headers = {'TRON-PRO-API-KEY': os.getenv('TRONGRID_API_KEY', '').strip()} if os.getenv('TRONGRID_API_KEY') else {}
    response = requests.post(base + '/wallet/gettransactioninfobyid', json={'value': txid}, headers=headers, timeout=20)
    response.raise_for_status()
    return response.json(), headers


def _reconcile_tron(sweep):
    route = sweep.transfer.route
    txid = sweep.provider_transaction_id
    info, headers = _tron_transaction(route, txid)
    if not info:
        transaction_payload = json.loads(_read_signed(sweep))
        expires_at = int(((transaction_payload.get('raw_data') or {}).get('expiration')) or 0)
        if expires_at and expires_at <= int(__import__('time').time() * 1000):
            _reset_for_next_stage(sweep)
            return 'advanced'
        try:
            broadcast_signed_operation(sweep)
        except Exception:
            pass
        return 'waiting'
    result = ((info.get('receipt') or {}).get('result') or '').upper()
    if result not in {'SUCCESS', 'SUCESS'}:
        sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
        sweep.last_error = 'The TRON sweep transaction failed on chain.'
        sweep.save(update_fields=['status', 'last_error', 'updated_at'])
        return 'failed'
    height = int(info.get('blockNumber') or 0)
    block_response = requests.post(route.rpc_url.rstrip('/') + '/wallet/getnowblock', json={}, headers=headers, timeout=20)
    block_response.raise_for_status()
    latest = int((((block_response.json().get('block_header') or {}).get('raw_data') or {}).get('number')) or 0)
    if not height or latest - height + 1 < route.finality_blocks:
        return 'waiting'
    if sweep.operation_stage == 'tron_gas_funding':
        tx_response = requests.post(route.rpc_url.rstrip('/') + '/wallet/gettransactionbyid', json={'value': txid}, headers=headers, timeout=20)
        tx_response.raise_for_status()
        contracts = ((tx_response.json().get('raw_data') or {}).get('contract') or [])
        value = ((contracts[0].get('parameter') or {}).get('value') or {}) if contracts else {}
        if (not contracts or contracts[0].get('type') != 'TransferContract'
                or not client_address_matches(route, value.get('to_address'), sweep.transfer.payment.deposit_address)
                or int(value.get('amount') or 0) <= 0):
            sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
            sweep.last_error = 'The finalized TRON fee funding transaction did not fund the payment wallet.'
            sweep.save(update_fields=['status', 'last_error', 'updated_at'])
            return 'failed'
        _reset_for_next_stage(sweep)
        return 'advanced'
    if sweep.operation_stage == 'tron_trc20':
        tx_response = requests.post(route.rpc_url.rstrip('/') + '/wallet/gettransactionbyid', json={'value': txid}, headers=headers, timeout=20)
        tx_response.raise_for_status()
        contracts = ((tx_response.json().get('raw_data') or {}).get('contract') or [])
        if not contracts or contracts[0].get('type') != 'TriggerSmartContract':
            sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
            sweep.last_error = 'The confirmed TRON sweep was not a token contract call.'
            sweep.save(update_fields=['status', 'last_error', 'updated_at'])
            return 'failed'
        value = ((contracts[0].get('parameter') or {}).get('value') or {})
        call_data = str(value.get('data') or '').lower().removeprefix('0x')
        client = _tron_client(route)
        expected_contract = client.to_hex_address(route.token_contract).lower()
        expected_destination = client.to_hex_address(sweep.destination_address).lower()[-40:]
        expected_source = client.to_hex_address(sweep.transfer.payment.deposit_address).lower()[-40:]
        call_valid = (
            client.to_hex_address(str(value.get('contract_address') or '')).lower() == expected_contract
            and call_data.startswith('a9059cbb')
            and call_data[8:72].endswith(expected_destination)
            and int(call_data[72:136] or '0', 16) >= int(sweep.transfer.amount_raw)
        )
        event_valid = any(
            str(log.get('address') or '').lower().endswith(expected_contract[-40:])
            and len(log.get('topics') or []) >= 3
            and str(log['topics'][0]).lower().removeprefix('0x') == TRANSFER_TOPIC.removeprefix('0x')
            and str(log['topics'][1]).lower().removeprefix('0x').endswith(expected_source)
            and str(log['topics'][2]).lower().removeprefix('0x').endswith(expected_destination)
            and int(str(log.get('data') or '0').removeprefix('0x') or '0', 16) >= int(sweep.transfer.amount_raw)
            for log in info.get('log') or []
        )
        valid = call_valid and event_valid
    elif sweep.operation_stage == 'tron_native':
        tx_response = requests.post(route.rpc_url.rstrip('/') + '/wallet/gettransactionbyid', json={'value': txid}, headers=headers, timeout=20)
        tx_response.raise_for_status()
        contracts = ((tx_response.json().get('raw_data') or {}).get('contract') or [])
        value = ((contracts[0].get('parameter') or {}).get('value') or {}) if contracts else {}
        valid = (
            bool(contracts)
            and contracts[0].get('type') == 'TransferContract'
            and client_address_matches(route, value.get('to_address'), sweep.destination_address)
            and client_address_matches(route, value.get('owner_address'), sweep.transfer.payment.deposit_address)
            and int(value.get('amount') or 0) > 0
        )
    else:
        valid = True
    if not valid:
        sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
        sweep.last_error = 'The confirmed TRON transaction did not prove the expected treasury transfer.'
        sweep.save(update_fields=['status', 'last_error', 'updated_at'])
        return 'failed'
    _complete(sweep, txid)
    return 'completed'


def client_address_matches(route, hex_address, base58_address):
    try:
        return _tron_client(route).to_hex_address(str(hex_address)).lower() == _tron_client(route).to_hex_address(base58_address).lower()
    except Exception:
        return False


def _reconcile_bitcoin(sweep):
    route = sweep.transfer.route
    base = route.rpc_url.rstrip('/')
    txid = sweep.provider_transaction_id
    response = requests.get(f'{base}/tx/{txid}/status', timeout=20)
    response.raise_for_status()
    tx_status = response.json()
    if not tx_status.get('confirmed'):
        try:
            broadcast_signed_operation(sweep)
        except Exception:
            pass
        return 'waiting'
    tip_response = requests.get(f'{base}/blocks/tip/height', timeout=20)
    tip_response.raise_for_status()
    tip = int(tip_response.text)
    height = int(tx_status.get('block_height') or 0)
    if not height or tip - height + 1 < route.finality_blocks:
        return 'waiting'
    tx_response = requests.get(f'{base}/tx/{txid}', timeout=20)
    tx_response.raise_for_status()
    outputs = tx_response.json().get('vout') or []
    if not any(
        item.get('scriptpubkey_address') == sweep.destination_address
        and int(item.get('value') or 0) > 0 for item in outputs
    ):
        sweep.status = CryptoPaymentV1Sweep.STATUS_FAILED
        sweep.last_error = 'The confirmed Bitcoin transaction did not pay the configured treasury address.'
        sweep.save(update_fields=['status', 'last_error', 'updated_at'])
        return 'failed'
    _complete(sweep, txid)
    return 'completed'


def reconcile_non_circle_sweep(sweep):
    protocol = sweep.transfer.route.protocol
    if protocol in {'evm_native', 'erc20'}:
        return _reconcile_evm(sweep)
    if protocol in {'solana_native', 'solana_spl'}:
        return _reconcile_solana(sweep)
    if protocol in {'tron_native', 'trc20'}:
        return _reconcile_tron(sweep)
    if protocol == 'bitcoin':
        return _reconcile_bitcoin(sweep)
    raise RuntimeError(f'No sweep reconciler is available for {protocol}.')
