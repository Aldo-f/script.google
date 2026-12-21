"""Persistent user/token registry stored in STORAGE_ROOT/users.json."""
import hashlib
import json
import secrets
import threading
import time
from pathlib import Path

from .config import settings


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class UserStore:
    def __init__(self, path: Path | None = None):
        self.path = path or (settings.STORAGE_ROOT / "users.json")
        self._lock = threading.Lock()
        self._users: list[dict] = []
        self._tokens: dict[str, str] = {}

    def load(self) -> None:
        with self._lock:
            self._users = []
            self._tokens = {}
            if not self.path.exists():
                return
            data = json.loads(self.path.read_text())
            for u in data.get("users", []):
                self._users.append(u)
                self._tokens[u["token_sha256"]] = u["user_id"]

    def _persist(self) -> None:
        payload = {"users": self._users}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2))
        tmp.replace(self.path)

    def add_user(self, user_id: str) -> str:
        with self._lock:
            if any(u["user_id"] == user_id for u in self._users):
                raise ValueError(f"user already exists: {user_id}")
            raw = secrets.token_urlsafe(32)
            entry = {
                "user_id": user_id,
                "token_sha256": token_hash(raw),
                "created": int(time.time()),
            }
            self._users.append(entry)
            self._tokens[entry["token_sha256"]] = user_id
            self._persist()
            return raw

    def rotate_token(self, user_id: str) -> str:
        """Create a fresh bearer token for an existing user, invalidating the old one.

        Returns the plaintext token once (only its hash is persisted). Raises
        ValueError when the user does not exist.
        """
        with self._lock:
            entry = next((u for u in self._users if u["user_id"] == user_id), None)
            if not entry:
                raise ValueError(f"user not found: {user_id}")
            old_hash = entry["token_sha256"]
            raw = secrets.token_urlsafe(32)
            entry["token_sha256"] = token_hash(raw)
            self._tokens.pop(old_hash, None)
            self._tokens[entry["token_sha256"]] = user_id
            self._persist()
            return raw

    def user_id_for_token(self, token: str) -> str | None:
        return self._tokens.get(token_hash(token))

    def delete_user(self, user_id: str) -> bool:
        with self._lock:
            entry = next((u for u in self._users if u["user_id"] == user_id), None)
            if not entry:
                return False
            self._users.remove(entry)
            self._tokens.pop(entry["token_sha256"], None)
            self._persist()
            return True

    def list_users(self) -> list[dict]:
        return [{"user_id": u["user_id"], "created": u["created"]} for u in self._users]


user_store = UserStore()