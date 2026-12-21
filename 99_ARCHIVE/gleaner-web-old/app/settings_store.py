"""Per-user sync settings, encrypted at rest with the per-tenant key."""
import base64
import json
import threading
from pathlib import Path

from .config import settings
from .crypto import decrypt_bytes, encrypt_bytes, tenant_hash

DEFAULT_MIN_AGE_DAYS = 30
DEFAULT_MIN_ATTACHMENT_MB = 10
MAX_MIN_AGE_DAYS = 3650
MAX_MIN_ATTACHMENT_MB = 1024


def _as_int(value, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


class UserSettingsStore:
    def __init__(self, root: Path | None = None):
        self.root = root or (settings.STORAGE_ROOT / "settings")
        self._lock = threading.Lock()

    @staticmethod
    def defaults() -> dict:
        return {
            "min_age_days": DEFAULT_MIN_AGE_DAYS,
            "min_attachment_mb": DEFAULT_MIN_ATTACHMENT_MB,
        }

    def _path(self, user_id: str) -> Path:
        return self.root / f"{tenant_hash(user_id)}.enc"

    def get(self, user_id: str) -> dict:
        path = self._path(user_id)
        if not path.exists():
            return self.defaults()
        try:
            raw = base64.b64decode(path.read_bytes())
            data = json.loads(decrypt_bytes(raw, user_id).decode("utf-8"))
        except (ValueError, OSError, UnicodeDecodeError):
            return self.defaults()
        return {
            "min_age_days": _as_int(data.get("min_age_days"), DEFAULT_MIN_AGE_DAYS,
                                    1, MAX_MIN_AGE_DAYS),
            "min_attachment_mb": _as_int(data.get("min_attachment_mb"),
                                         DEFAULT_MIN_ATTACHMENT_MB,
                                         1, MAX_MIN_ATTACHMENT_MB),
        }

    def save(self, user_id: str, min_age_days, min_attachment_mb) -> dict:
        clean = {
            "min_age_days": _as_int(min_age_days, DEFAULT_MIN_AGE_DAYS,
                                    1, MAX_MIN_AGE_DAYS),
            "min_attachment_mb": _as_int(min_attachment_mb, DEFAULT_MIN_ATTACHMENT_MB,
                                         1, MAX_MIN_ATTACHMENT_MB),
        }
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self._path(user_id)
            blob = encrypt_bytes(json.dumps(clean).encode("utf-8"), user_id)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(base64.b64encode(blob))
            tmp.replace(path)
        return clean


user_settings_store = UserSettingsStore()
