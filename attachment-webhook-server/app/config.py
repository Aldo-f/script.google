"""Runtime configuration, read once from environment variables."""
import base64
import os
import re
from binascii import Error as BinasciiError
from pathlib import Path
from urllib.parse import urlparse

_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
_EMAIL_RE = re.compile(r"^[^@\s|<>]+@[^@\s|<>]+\.[^@\s|<>]+$")


def _env_bool(name: str, default: bool = True) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _looks_like_placeholder(value: str) -> bool:
    normalized = value.strip().lower().replace("_", "-").replace(" ", "-")
    if not normalized:
        return True
    markers = (
        "change-me", "changeme", "replace-me", "replaceme",
        "your-token", "your-secret", "your-key", "fixme", "todo", "dummy",
    )
    return any(marker in normalized for marker in markers)


def decode_key_material(raw: str) -> bytes:
    """Strictly decode a hex or urlsafe-base64 key.

    Unlike ``base64.urlsafe_b64decode`` on its own, characters outside the
    base64 alphabet are rejected instead of silently discarded, so a typo'd
    key fails loudly instead of deriving a different key. Missing padding is
    still tolerated. Raises ValueError on any malformed input.
    """
    raw = (raw or "").strip()
    if not raw:
        raise ValueError("empty key material")
    if _HEX_RE.fullmatch(raw) and len(raw) % 2 == 0:
        return bytes.fromhex(raw)
    # Reject misplaced/excess padding before decoding; validate=True then
    # rejects every character outside the (urlsafe) base64 alphabet.
    body = raw.rstrip("=")
    if "=" in body or len(raw) - len(body) > 2 or len(body) % 4 == 1:
        raise ValueError("invalid base64 padding")
    padded = body + "=" * (-len(body) % 4)
    try:
        return base64.b64decode(padded, altchars=b"-_", validate=True)
    except (ValueError, BinasciiError) as exc:
        raise ValueError("not valid hex or base64") from exc


def _decoded_key_length(raw: str) -> int:
    """Decoded key length; 0 means the value cannot be strictly decoded."""
    try:
        return len(decode_key_material(raw))
    except ValueError:
        return 0


class Settings:
    HOST = os.getenv("HOST", "0.0.0.0")
    PORT = int(os.getenv("PORT", "8000"))

    # An explicitly empty/blank STORAGE_ROOT means "use the default", matching
    # the Docker entrypoint's ${STORAGE_ROOT:-...} expansion.
    STORAGE_ROOT = Path(
        (os.getenv("STORAGE_ROOT") or "").strip() or "/data/gmail-attachments"
    ).resolve()
    # No localhost default: emailed links must point at the real deployment,
    # so validate() refuses to start until this is set explicitly.
    PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")

    # Secrets — never commit real values; supplied through the environment.
    # Stripped on read so a trailing newline from an env file/secret mount
    # does not make every comparison fail while validate() still passes.
    USER_MASTER_KEY = os.getenv("USER_MASTER_KEY", "").strip()
    USER_KEY_SALT = os.getenv("USER_KEY_SALT", "gleaner-v1")
    SIGNING_SECRET = os.getenv("SIGNING_SECRET", "").strip()
    ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "").strip()

    # Signed download links live for 7 days by default; 0 means never expire.
    DOWNLOAD_TTL_HOURS = int(os.getenv("DOWNLOAD_TTL_HOURS", "168"))
    SECURE_COOKIES = _env_bool("SECURE_COOKIES", True)

    # SMTP. SMTP_HOST distinguishes three states:
    #   unset (None)  -> misconfiguration; validate() refuses to start
    #   empty ("")    -> explicit mock/no-mail mode (tests, local dev)
    #   a hostname    -> real delivery, including "localhost" relays
    _smtp_host = os.getenv("SMTP_HOST")
    SMTP_HOST = None if _smtp_host is None else _smtp_host.strip()
    SMTP_PORT = int(os.getenv("SMTP_PORT", "25"))
    SMTP_USER = (os.getenv("SMTP_USER") or "").strip() or None
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD") or None
    SMTP_TLS = _env_bool("SMTP_TLS", False)
    SMTP_FROM = os.getenv("SMTP_FROM", "").strip()
    SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME", "Gleaner").strip() or "Gleaner"

    RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "0"))
    # How often the background maintenance loop retries queued notification
    # emails (and, at most hourly, purges expired archives). 0 disables the
    # periodic loop; the startup run still happens.
    MAINTENANCE_INTERVAL_SECONDS = int(os.getenv("MAINTENANCE_INTERVAL_SECONDS", "300"))
    UI_TITLE = "Gleaner — Gmail Attachments"

    @classmethod
    def ensure_dirs(cls) -> None:
        (cls.STORAGE_ROOT / "users").mkdir(parents=True, exist_ok=True)

    @classmethod
    def validate(cls) -> None:
        problems: list[str] = []

        def check_secret(name: str, value: str, min_len: int) -> None:
            if not value or not value.strip():
                problems.append(f"{name} is not set")
            elif _looks_like_placeholder(value):
                problems.append(f"{name} is a placeholder")
            elif len(value.strip()) < min_len:
                problems.append(f"{name} is too short (minimum {min_len} characters)")

        check_secret("USER_MASTER_KEY", cls.USER_MASTER_KEY, 16)
        check_secret("SIGNING_SECRET", cls.SIGNING_SECRET, 16)
        check_secret("ADMIN_TOKEN", cls.ADMIN_TOKEN, 8)

        if cls.USER_MASTER_KEY and not _looks_like_placeholder(cls.USER_MASTER_KEY):
            if _decoded_key_length(cls.USER_MASTER_KEY) < 16:
                problems.append("USER_MASTER_KEY must strictly decode to at least 16 bytes")

        url = (cls.PUBLIC_BASE_URL or "").strip()
        if not url:
            problems.append("PUBLIC_BASE_URL is not set")
        elif _looks_like_placeholder(url):
            problems.append("PUBLIC_BASE_URL is a placeholder")
        else:
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                problems.append("PUBLIC_BASE_URL must be an absolute http(s) URL")

        # SMTP: omitting SMTP_HOST must not silently disable notifications.
        if cls.SMTP_HOST is None:
            problems.append(
                "SMTP_HOST is not set (set a relay host, or an empty value "
                "for explicit mock/no-mail mode)"
            )
        elif cls.SMTP_HOST == "":
            if cls.SMTP_USER or cls.SMTP_PASSWORD:
                problems.append("SMTP_USER/SMTP_PASSWORD are set but SMTP_HOST is empty (mock mode)")
        else:
            if not cls.SMTP_FROM:
                problems.append("SMTP_FROM is not set (required when SMTP_HOST is set)")
            elif not _EMAIL_RE.fullmatch(cls.SMTP_FROM) or cls.SMTP_FROM.lower().endswith(
                ("@example.com", ".example")
            ):
                problems.append("SMTP_FROM must be a real sender email address")
            if not 1 <= cls.SMTP_PORT <= 65535:
                problems.append("SMTP_PORT must be between 1 and 65535")
            if bool(cls.SMTP_USER) != bool(cls.SMTP_PASSWORD):
                problems.append("SMTP_USER and SMTP_PASSWORD must be set together")

        if cls.DOWNLOAD_TTL_HOURS < 0:
            problems.append("DOWNLOAD_TTL_HOURS must be 0 or greater")
        if cls.RETENTION_DAYS < 0:
            problems.append("RETENTION_DAYS must be 0 or greater")
        if cls.MAINTENANCE_INTERVAL_SECONDS < 0:
            problems.append("MAINTENANCE_INTERVAL_SECONDS must be 0 or greater")

        if problems:
            raise RuntimeError("Refusing to start: " + "; ".join(problems))
        cls.ensure_dirs()


settings = Settings()
