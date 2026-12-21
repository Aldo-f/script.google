from cryptography.fernet import Fernet
from app.config import settings


def get_fernet() -> Fernet:
    # Ensure key is 32 bytes URL-safe base64
    key = settings.ENCRYPTION_KEY.encode()
    if len(key) != 32:
        # Pad or truncate to 32 bytes
        key = key.ljust(32, b'0')[:32]
    import base64
    key_b64 = base64.urlsafe_b64encode(key)
    return Fernet(key_b64)


def encrypt_token(token: str) -> str:
    f = get_fernet()
    return f.encrypt(token.encode()).decode()


def decrypt_token(encrypted_token: str) -> str:
    f = get_fernet()
    return f.decrypt(encrypted_token.encode()).decode()