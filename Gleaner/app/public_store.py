"""Waitlist, support audit and funnel counts.

Privacy: waitlist entries (email + how full) are Fernet-encrypted at rest
with a dedicated derived key; support audit stores only id/category/time;
funnel stores only aggregate counters, never identifiers or content.
"""
import json
import threading
import time
import uuid
from pathlib import Path

from .config import settings
from .crypto import decrypt_bytes_for_hash, encrypt_bytes_for_hash

_lock = threading.Lock()
_WAITLIST_KEY = "gleaner-waitlist-v1"


def _dir() -> Path:
    d = settings.STORAGE_ROOT / "public"
    d.mkdir(parents=True, exist_ok=True)
    return d


def add_waitlist(email: str, gmail_full: str, lang: str) -> str:
    entry = {"id": uuid.uuid4().hex[:12], "email": email,
             "gmail_full": gmail_full[:80], "lang": lang,
             "ts": int(time.time())}
    blob = encrypt_bytes_for_hash(json.dumps(entry).encode(), _WAITLIST_KEY)
    with _lock:
        with open(_dir() / "waitlist.enc", "ab") as fh:
            fh.write(blob + b"\n")
    return entry["id"]


def list_waitlist() -> list[dict]:
    path = _dir() / "waitlist.enc"
    if not path.exists():
        return []
    out = []
    for line in path.read_bytes().splitlines():
        if line.strip():
            out.append(json.loads(decrypt_bytes_for_hash(line, _WAITLIST_KEY)))
    return out


def audit_support(ticket_id: str, category: str) -> None:
    cutoff = int(time.time()) - settings.AUDIT_RETENTION_DAYS * 86400
    path = _dir() / "support-audit.json"
    with _lock:
        rows = []
        if path.exists():
            try:
                rows = json.loads(path.read_text())
            except Exception:
                rows = []
        rows = [r for r in rows if r.get("ts", 0) >= cutoff]
        rows.append({"id": ticket_id, "category": category,
                     "ts": int(time.time())})
        path.write_text(json.dumps(rows))


def funnel(event: str) -> None:
    if event not in ("landing", "demo", "waitlist", "login", "dry_run",
                     "first_sync", "support"):
        return
    path = _dir() / "funnel.json"
    with _lock:
        counts = {}
        if path.exists():
            try:
                counts = json.loads(path.read_text())
            except Exception:
                counts = {}
        counts[event] = int(counts.get(event, 0)) + 1
        path.write_text(json.dumps(counts))


def funnel_counts() -> dict:
    path = _dir() / "funnel.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}
