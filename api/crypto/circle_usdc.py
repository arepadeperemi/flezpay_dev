import requests
import json
import uuid
import os
import base64
from decimal import Decimal
from pathlib import Path
from django.conf import settings
from datetime import datetime
from dotenv import load_dotenv
from api.crypto.chain_config import ASSET_CHAINS, chain_environment

# Always import crypto libraries for ciphertext generation
from Crypto.PublicKey import RSA
from Crypto.Cipher import PKCS1_OAEP
from Crypto.Hash import SHA256

# Load environment variables from .env file
load_dotenv()


# Circle USDC configuration
# Supported networks mapping
SUPPORTED_NETWORKS = {
    chain: config["circle_network"]
    for chain, config in ASSET_CHAINS["USDC"].items()
    if config["circle_network"]
}

def uuid7str():
    """Generate UUID7 string - using uuid4 as fallback if uuid7 not available"""
    if hasattr(uuid, 'uuid7'):
        return str(uuid.uuid7())
    try:
        from uuid_extensions import uuid7str as _uuid7str
        return _uuid7str()
    except ImportError:
        return str(uuid.uuid4())


class CircleUSDC:
    """Class for managing Circle USDC wallet operations using direct API calls"""
    
    def __init__(self, api_key=None, base_url=None, chain=None):
        """
        Initialize Circle USDC wallet handler
        
        Args:
            api_key: Circle API key (defaults to environment variable)
            base_url: Circle API base URL (defaults to environment variable)
        """
        # Get API key - use CIRCLE_USDC_TESTNET as per helper script
        if api_key:
            self.api_key = api_key
        else:
            environment = chain_environment(chain) if chain else None
            if environment == 'testnet':
                self.api_key = (
                    os.getenv('CIRCLE_USDC_TESTNET')
                    or ''
                )
            else:
                self.api_key = (
                    os.getenv('CIRCLE_USDC_API_KEY')
                    or ''
                )
        
        self.BASE_URL = base_url or os.getenv('CIRCLE_BASE_URL', 'https://api.circle.com/v1')
        self.base_url = self.BASE_URL  # Keep both for compatibility
        self.hex_encoded_entity_secret = os.getenv('HEX_ENCODED_ENTITY_SECRET_KEY', '')
        
        if not self.api_key:
            raise Exception("Circle API key not configured. Set CIRCLE_USDC_TESTNET for testnet or CIRCLE_USDC_API_KEY for mainnet.")
        if not self.hex_encoded_entity_secret:
            raise Exception("Entity secret not configured. Set HEX_ENCODED_ENTITY_SECRET_KEY environment variable.")
        
        
        self.headers = {
            "X-Request-Id": uuid7str(),
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
    
    def __createPublicKey(self):
        """Get Circle public key for encryption (matches helper script)"""
        try:
            url = "https://api.circle.com/v1/w3s/config/entity/publicKey"
            response = requests.get(url, headers=self.headers, timeout=30)
            if response.ok:
                json_response = response.json()
                return json_response['data']['publicKey']
            else:
                raise Exception({'success': False, "message": str(response.text)})
        except requests.RequestException as e:
            raise Exception({'success': False, "message": str(e)})
    
    def __generateCiphertextEntity(self):
        """Generate encrypted entity secret for Circle API (matches helper script exactly)"""
        try:
            # Clean the hex string - remove hyphens, spaces, and other non-hex characters
            # This handles both UUID format (with hyphens) and pure hex format
            hex_clean = ''.join(c for c in self.hex_encoded_entity_secret if c in '0123456789abcdefABCDEF')
            
            if len(hex_clean) != 64:
                raise Exception(f"Invalid entity secret length. Expected 64 hex characters, got {len(hex_clean)}. Original length: {len(self.hex_encoded_entity_secret)}")
            
            # Convert hex string to bytes
            entity_secret = bytes.fromhex(hex_clean)
            
            if len(entity_secret) != 32:
                raise Exception(f"Invalid entity secret byte length. Expected 32 bytes, got {len(entity_secret)}")
            
            public_key = RSA.importKey(self.__createPublicKey())
            cipher_rsa = PKCS1_OAEP.new(key=public_key, hashAlgo=SHA256)
            encrypted_data = cipher_rsa.encrypt(entity_secret)

            # encode to base64
            encrypted_data_base64 = base64.b64encode(encrypted_data)
            ciphertext = encrypted_data_base64.decode()
            
            return ciphertext
        except Exception as e:
            raise Exception({'success': False, "message": str(e)})
    
    def _generate_ciphertext_entity(self):
        """Alias for __generateCiphertextEntity for backward compatibility"""
        return self.__generateCiphertextEntity()
    
    def createPublicKey(self):
        """Alias for __createPublicKey for backward compatibility"""
        return self.__createPublicKey()
    
    def createWalletSet(self, idempotency_key=None):
        """Create a new wallet set using direct API calls (matches helper script)"""
        try:
            ciphertext = self.__generateCiphertextEntity()
            
            url = f"{self.BASE_URL}/w3s/developer/walletSets"
            payload = {
                "entitySecretCiphertext": ciphertext,
                "idempotencyKey": idempotency_key or uuid7str()
            }

            response = requests.post(url, json=payload, headers=self.headers, timeout=30)
            
            if response.ok:
                json_response = response.json()
                wallet_set_id = json_response['data']['walletSet']['id']
                return wallet_set_id
            else:
                error_response = response.json() if response.content else {}
                error_code = error_response.get('code', 'N/A')
                error_msg = error_response.get('message', response.text if not error_response else 'Unknown error')

                # Check for specific error codes
                if error_code == 156013:
                    # Entity secret is invalid - likely not registered
                    raise Exception(
                        f"Entity secret is invalid or not registered with Circle.\n\n"
                        f"Error Code: {error_code}\n"
                        f"Error Message: {error_msg}\n\n"
                        f"To fix this:\n"
                        f"1. Make sure your entity secret is registered with Circle\n"
                        f"2. Run the registration script: python register_circle_entity_secret.py\n"
                        f"3. Or register via Circle's Developer Console\n"
                        f"4. Verify your HEX_ENCODED_ENTITY_SECRET_KEY in .env matches the registered secret\n\n"
                        f"Entity secret being used: {self.hex_encoded_entity_secret[:8]}...{self.hex_encoded_entity_secret[-8:]}\n"
                        f"Reference: https://developers.circle.com/wallets/dev-controlled/register-entity-secret#python"
                    )
                elif error_code == 156016:
                    # Entity secret not set
                    raise Exception(
                        f"Entity secret has not been registered with Circle.\n\n"
                        f"Error Code: {error_code}\n"
                        f"Error Message: {error_msg}\n\n"
                        f"Please register your entity secret by running:\n"
                        f"  python register_circle_entity_secret.py\n\n"
                        f"Reference: https://developers.circle.com/wallets/dev-controlled/register-entity-secret#python"
                    )
                else:
                    raise Exception(f"Failed to create wallet set: {error_msg} (Error Code: {error_code})")
        except requests.RequestException as e:
            raise Exception(f"Exception when calling WalletSetsApi->get_wallet_sets: {str(e)}")
        except Exception as e:
            raise

    def create_checkout_wallet(self, chain, idempotency_key):
        """Create a unique Circle-managed USDC deposit wallet for one checkout.

        The idempotency key must be stable for a payment session so that a retry
        after an API timeout returns the same wallet instead of creating another.
        """
        chain_code = str(chain or '').strip().upper()
        if chain_code not in SUPPORTED_NETWORKS:
            raise ValueError(f'Circle does not support USDC wallets on {chain_code or "the requested chain"}.')
        if not idempotency_key:
            raise ValueError('A stable Circle idempotency key is required for checkout wallets.')

        from uuid import NAMESPACE_URL, uuid5

        wallet_set_key = str(uuid5(NAMESPACE_URL, f'flezpay:checkout:{idempotency_key}:wallet-set'))
        wallet_key = str(uuid5(NAMESPACE_URL, f'flezpay:checkout:{idempotency_key}:wallet'))
        wallet_set_id = self.createWalletSet(wallet_set_key)
        payload = {
            'idempotencyKey': wallet_key,
            'blockchains': [SUPPORTED_NETWORKS[chain_code]],
            'accountType': 'EOA',
            'count': 1,
            'entitySecretCiphertext': self.__generateCiphertextEntity(),
            'walletSetId': wallet_set_id,
        }
        response = requests.post(
            f'{self.BASE_URL}/w3s/developer/wallets',
            json=payload,
            headers={**self.headers, 'X-Request-Id': uuid7str()},
            timeout=30,
        )
        response.raise_for_status()
        wallets = response.json().get('data', {}).get('wallets') or []
        if len(wallets) != 1 or not wallets[0].get('id') or not wallets[0].get('address'):
            raise RuntimeError('Circle returned an incomplete checkout wallet response.')
        wallet = wallets[0]
        if str(wallet.get('blockchain') or '').upper() != SUPPORTED_NETWORKS[chain_code]:
            raise RuntimeError('Circle returned a wallet on a different blockchain than requested.')
        return {
            'wallet_id': wallet['id'],
            'address': wallet['address'],
            'blockchain': wallet['blockchain'],
            'wallet_set_id': wallet_set_id,
        }
    
    def get_wallet(self, wallet_id):
        """
        Get wallet details from Circle (matches helper script)
        
        Args:
            wallet_id: Circle wallet ID
            
        Returns:
            dict: Wallet information
        """
        try:
            url = f"{self.BASE_URL}/w3s/wallets/{wallet_id}"
            response = requests.get(url, headers=self.headers, timeout=30)
            
            if response.status_code == 200:
                transfer_info = response.json()
                return transfer_info
            else:
                raise Exception(f"Failed to get wallet: {response.text}")
        except (Exception, requests.RequestException) as e:
            raise Exception(str(e))

    def list_transactions(self, wallet_id, page_size=50):
        """List Circle wallet transactions, filtered to one wallet."""
        response = requests.get(
            f'{self.BASE_URL}/w3s/transactions',
            params={'walletId': wallet_id, 'pageSize': min(max(int(page_size), 1), 100), 'includeAll': 'true'},
            headers={**self.headers, 'X-Request-Id': uuid7str()}, timeout=30,
        )
        response.raise_for_status()
        payload = response.json().get('data', {})
        items = payload.get('transactions', [])
        return items if isinstance(items, list) else []

    def usdc_token_ids(self, wallet_id):
        """Resolve USDC token IDs from Circle's indexed wallet balance metadata."""
        response = requests.get(
            f'{self.BASE_URL}/w3s/wallets/{wallet_id}/balances',
            params={'includeAll': 'true'},
            headers={**self.headers, 'X-Request-Id': uuid7str()}, timeout=30,
        )
        response.raise_for_status()
        balances = response.json().get('data', {}).get('tokenBalances') or []
        token_ids = set()
        for balance in balances:
            token = balance.get('token') or {}
            if str(token.get('symbol') or '').upper() == 'USDC':
                token_id = token.get('id') or balance.get('tokenId')
                if token_id:
                    token_ids.add(str(token_id))
        return token_ids

    def transfer_usdc(self, wallet_id, destination_address, amount, token_id, idempotency_key):
        """Initiate a USDC transfer from a Circle-managed checkout wallet."""
        if Decimal(str(amount)) <= 0 or not token_id:
            raise ValueError('A positive transfer amount and Circle USDC token ID are required.')
        payload = {
            'idempotencyKey': str(idempotency_key),
            'walletId': wallet_id,
            'tokenId': token_id,
            'destinationAddress': destination_address,
            'amounts': [str(amount)],
            'feeLevel': 'MEDIUM',
            'entitySecretCiphertext': self.__generateCiphertextEntity(),
        }
        response = requests.post(
            f'{self.BASE_URL}/w3s/developer/transactions/transfer',
            json=payload,
            headers={**self.headers, 'X-Request-Id': uuid7str()}, timeout=30,
        )
        response.raise_for_status()
        return response.json().get('data', {})

    def get_transaction(self, transaction_id):
        """Fetch the latest status for a Circle transaction."""
        response = requests.get(
            f'{self.BASE_URL}/w3s/transactions/{transaction_id}',
            headers={**self.headers, 'X-Request-Id': uuid7str()}, timeout=30,
        )
        response.raise_for_status()
        return response.json().get('data', {}).get('transaction', {})
