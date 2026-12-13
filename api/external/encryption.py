from cryptography.fernet import Fernet
from dotenv import load_dotenv
import os
load_dotenv()


class Encryption:

    def __init__(self, key: bytes = None):
        configured_key = key if key is not None else os.getenv('ENC_KEY')
        if not configured_key:
            raise ValueError("ENC_KEY is required for encrypted wallet storage")
        if isinstance(configured_key, str):
            configured_key = configured_key.encode('ascii')
        self.key = configured_key
        self.fernet = Fernet(self.key)

    def encrypt(self, plaintext: str) -> bytes:
        return self.fernet.encrypt(plaintext.encode())

    def decrypt(self, ciphertext: bytes) -> str:
        try:
            if isinstance(ciphertext, str):
                ciphertext = ciphertext.encode('ascii')
            return self.fernet.decrypt(ciphertext).decode()
        except Exception:
            return ""

    def get_key(self) -> str:
        return self.key.decode('ascii')

    @staticmethod
    def generate_key() -> str:
        return Fernet.generate_key().decode()



if __name__ == "__main__":
    encrypt = Encryption()
    print(encrypt.encrypt('Hello'))
