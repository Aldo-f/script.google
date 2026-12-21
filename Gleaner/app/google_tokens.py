"""Encrypted, per-tenant storage of Google refresh tokens.

The refresh token grants Gmail access, so it is never written in plaintext.
File names are derived from tenant_hash(user_id), never from request input.
"""
import base64
import json
import threading
import time
from pathlib import Path

from .config import settings
from .crypto import decrypt_bytes, encrypt_bytes, tenant_hash


class GoogleTokenStore:
    def __init__(self, root: Path | None = None):
        self.root = root or (settings.STORAGE_ROOT / "google_tokens")
        self._lock = threading.Lock()

    def _path(self, user_id: str) -> Path:
        return self.root / f"{tenant_hash(user_id)}.enc"

    def save(self, user_id: str, refresh_token: str | None) -> bool:
        """Store (or overwrite) the refresh token. Returns False when absent."""
        if not refresh_token:
            return False
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self._path(user_id)
            blob = encrypt_bytes(
                json.dumps({"refresh_token": refresh_token, "saved_at": int(time.time())}).encode("utf-8"),
                user_id,
            )
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(base64.b64encode(blob))
            tmp.replace(path)
        return True

    def get(self, user_id: str) -> str | None:
        path = self._path(user_id)
        if not path.exists():
            return None
        try:
            raw = base64.b64decode(path.read_bytes())
            data = json.loads(decrypt_bytes(raw, user_id).decode("utf-8"))
            return data.get("refresh_token")
        except (ValueError, OSError, UnicodeDecodeError):
            return None

    def saved_at(self, user_id: str) -> int | None:
        path = self._path(user_id)
        if not path.exists():
            return None
        try:
            raw = base64.b64decode(path.read_bytes())
            data = json.loads(decrypt_bytes(raw, user_id).decode("utf-8"))
            return data.get("saved_at")
        except (ValueError, OSError, UnicodeDecodeError):
            return None

    def token_age_days(self, user_id: str) -> float | None:
        saved = self.saved_at(user_id)
        if not saved:
            return None
        return max(0.0, (time.time() - saved) / 86400)

    def has_token(self, user_id: str) -> bool:
        return self._path(user_id).exists()

    def delete(self, user_id: str) -> None:
        with self._lock:
            self._path(user_id).unlink(missing_ok=True)


google_token_store = GoogleTokenStore()
