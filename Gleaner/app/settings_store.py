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
            "sort_order": "oldest",
            "exclude_labels": "",
            "exclude_senders": "",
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
        return self._clean(data)

    @staticmethod
    def _clean(data: dict) -> dict:
        sort = data.get("sort_order")
        return {
            "min_age_days": _as_int(data.get("min_age_days"), DEFAULT_MIN_AGE_DAYS,
                                    1, MAX_MIN_AGE_DAYS),
            "min_attachment_mb": _as_int(data.get("min_attachment_mb"),
                                         DEFAULT_MIN_ATTACHMENT_MB,
                                         1, MAX_MIN_ATTACHMENT_MB),
            "sort_order": sort if sort in ("oldest", "largest", "newest") else "oldest",
            "exclude_labels": str(data.get("exclude_labels") or "")[:500],
            "exclude_senders": str(data.get("exclude_senders") or "")[:500],
        }

    def save(self, user_id: str, min_age_days, min_attachment_mb,
             sort_order: str = "oldest", exclude_labels: str = "",
             exclude_senders: str = "") -> dict:
        clean = self._clean({
            "min_age_days": min_age_days,
            "min_attachment_mb": min_attachment_mb,
            "sort_order": sort_order,
            "exclude_labels": exclude_labels,
            "exclude_senders": exclude_senders,
        })
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self._path(user_id)
            blob = encrypt_bytes(json.dumps(clean).encode("utf-8"), user_id)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(base64.b64encode(blob))
            tmp.replace(path)
        return clean


user_settings_store = UserSettingsStore()


def delete_settings(user_id: str) -> None:
    user_settings_store._path(user_id).unlink(missing_ok=True)
