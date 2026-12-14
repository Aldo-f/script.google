"""Persistent user/token registry stored in STORAGE_ROOT/users.json.

Only SHA-256 hashes of bearer tokens are persisted. User records also carry a
revocation flag and the list of capability links that their owner has revoked.

User ids are email addresses. They are validated and normalized (stripped,
lowercased) on creation — in particular they may not contain "|", the session
cookie field delimiter, or whitespace/control characters. Records loaded from
disk are grandfathered as-is so pre-validation accounts keep working.
"""
import copy
import hashlib
import json
import secrets
import threading
import time
from pathlib import Path

from email_validator import EmailNotValidError, validate_email

from .config import settings
from .crypto import tenant_hash
from .storage import atomic_write


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_user_id(user_id: str) -> str:
    """Validate a new user id as an email address and normalize it.

    Raises ValueError for anything that is not a plausible email address.
    """
    if not isinstance(user_id, str):
        raise ValueError("user_id must be an email address")
    candidate = user_id.strip().lower()
    if not candidate or "|" in candidate or any(c.isspace() for c in candidate):
        raise ValueError(f"invalid user_id (must be an email address): {user_id!r}")
    try:
        validate_email(candidate, check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValueError(f"invalid user_id (must be an email address): {user_id!r}") from exc
    return candidate


def is_valid_email(value: str) -> bool:
    try:
        normalize_user_id(value)
    except ValueError:
        return False
    return True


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
                u.setdefault("revoked", False)
                u["revoked_downloads"] = list(u.get("revoked_downloads") or [])
                self._users.append(u)
                if not u["revoked"]:
                    self._tokens[u["token_sha256"]] = u["user_id"]

    def _persist(self) -> None:
        """Atomically write the registry (caller must hold ``self._lock``)."""
        atomic_write(self.path, json.dumps({"users": self._users}, indent=2).encode())

    def _commit(self, mutate) -> None:
        """Apply ``mutate`` and persist; roll back in-memory state on failure.

        Without this, a failed persist left e.g. a new user in memory whose
        token was never returned, and every retry then failed with
        "user already exists".
        """
        snapshot_users = copy.deepcopy(self._users)
        snapshot_tokens = dict(self._tokens)
        try:
            mutate()
            self._persist()
        except BaseException:
            self._users = snapshot_users
            self._tokens = snapshot_tokens
            raise

    def _find(self, user_id: str) -> dict | None:
        # Compare normalized forms: grandfathered records may store a
        # mixed-case id, and add_user("alice@example.com") must still be
        # rejected as a duplicate of "Alice@Example.com" instead of
        # creating a second account/tenant.
        wanted = user_id.strip().lower() if isinstance(user_id, str) else user_id
        return next(
            (u for u in self._users
             if isinstance(u.get("user_id"), str)
             and u["user_id"].strip().lower() == wanted),
            None,
        )

    def _find_by_tenant(self, tenant: str) -> dict | None:
        return next((u for u in self._users if tenant_hash(u["user_id"]) == tenant), None)

    def add_user(self, user_id: str) -> str:
        user_id = normalize_user_id(user_id)
        with self._lock:
            if self._find(user_id):
                raise ValueError(f"user already exists: {user_id}")
            raw = secrets.token_urlsafe(32)
            entry = {
                "user_id": user_id,
                "token_sha256": token_hash(raw),
                "created": int(time.time()),
                "revoked": False,
                "revoked_downloads": [],
            }

            def mutate() -> None:
                self._users.append(entry)
                self._tokens[entry["token_sha256"]] = user_id

            self._commit(mutate)
            return raw

    def user_id_for_token(self, token: str) -> str | None:
        with self._lock:
            return self._tokens.get(token_hash(token))

    def is_user_revoked(self, user_id: str) -> bool:
        with self._lock:
            entry = self._find(user_id)
            return bool(entry and entry.get("revoked", False))

    def revoke_user(self, user_id: str) -> None:
        with self._lock:
            entry = self._find(user_id)
            if not entry:
                raise ValueError(f"unknown user: {user_id}")

            def mutate() -> None:
                entry["revoked"] = True
                self._tokens.pop(entry["token_sha256"], None)

            self._commit(mutate)

    def rotate_token(self, user_id: str) -> str:
        with self._lock:
            entry = self._find(user_id)
            if not entry:
                raise ValueError(f"unknown user: {user_id}")
            if entry.get("revoked", False):
                raise ValueError(f"user is revoked: {user_id}")
            raw = secrets.token_urlsafe(32)
            new_hash = token_hash(raw)

            def mutate() -> None:
                self._tokens.pop(entry["token_sha256"], None)
                entry["token_sha256"] = new_hash
                # Canonical stored id, not the caller's spelling: a
                # case-variant rotation of a grandfathered mixed-case
                # record must keep the same tenant hash/archives.
                self._tokens[new_hash] = entry["user_id"]

            self._commit(mutate)
            return raw

    def revoke_download(self, user_id: str, download_id: str) -> None:
        with self._lock:
            entry = self._find(user_id)
            if not entry:
                raise ValueError(f"unknown user: {user_id}")
            if download_id in entry.get("revoked_downloads", []):
                return

            def mutate() -> None:
                entry.setdefault("revoked_downloads", []).append(download_id)

            self._commit(mutate)

    def is_download_revoked(self, tenant: str, download_id: str) -> bool:
        with self._lock:
            entry = self._find_by_tenant(tenant)
            return bool(entry and download_id in entry.get("revoked_downloads", []))

    def user_id_for_tenant(self, tenant: str) -> str | None:
        with self._lock:
            entry = self._find_by_tenant(tenant)
            return entry["user_id"] if entry else None

    def list_users(self) -> list[dict]:
        with self._lock:
            return [
                {"user_id": u["user_id"], "created": u["created"],
                 "revoked": bool(u.get("revoked", False))}
                for u in self._users
            ]


user_store = UserStore()
