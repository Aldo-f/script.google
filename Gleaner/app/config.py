"""Runtime configuration, read once from environment variables."""
import os
from pathlib import Path


# Label used by both the legacy Apps Script cleaner and the Python Gmail sync.
# Marking rewritten messages keeps a second run from picking them up again.
PROCESSED_LABEL = "bijlagen-verwerkt"
APP_VERSION = os.getenv("APP_VERSION", "3.2.0")
BUILD_ID = os.getenv("BUILD_ID", "2026-12-16")


class Settings:
    HOST = os.getenv("HOST", "0.0.0.0")
    PORT = int(os.getenv("PORT", "8000"))

    STORAGE_ROOT = Path(os.getenv("STORAGE_ROOT", "/data/gmail-attachments")).resolve()
    PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

    # Default test user for E2E / TDD
    DEFAULT_TEST_USER = os.getenv("DEFAULT_TEST_USER", "usful.web@gmail.com")

    # Secrets
    USER_MASTER_KEY = os.getenv("USER_MASTER_KEY", "")
    USER_KEY_SALT = os.getenv("USER_KEY_SALT", "gleaner-v1")
    SIGNING_SECRET = os.getenv("SIGNING_SECRET", "")
    ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")

    # Google OAuth (sign-in with Google)
    GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
    GOOGLE_REDIRECT_URI = os.getenv(
        "GOOGLE_REDIRECT_URI",
        "https://gleaner.aldof.duckdns.org/auth/google/callback",
    )

    # SMTP
    SMTP_HOST = os.getenv("SMTP_HOST", "localhost")
    SMTP_PORT = int(os.getenv("SMTP_PORT", "25"))
    SMTP_USER = os.getenv("SMTP_USER") or None
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD") or None
    SMTP_TLS = os.getenv("SMTP_TLS", "false").lower() == "true"
    SMTP_FROM = os.getenv("SMTP_FROM", "noreply@example.com")
    SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME", "Gleaner")

    RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "0"))
    UI_TITLE = "Gleaner — Gmail Bijlagen"

    # Maximum number of Gmail messages handled by one manual sync run.
    SYNC_MAX_MESSAGES = int(os.getenv("SYNC_MAX_MESSAGES", "50"))

    # Minimum seconds between two manual syncs by the same user (0 = no limit).
    SYNC_COOLDOWN_SECONDS = int(os.getenv("SYNC_COOLDOWN_SECONDS", "30"))

    # Signed download links expire after this many days (0 = never).
    DOWNLOAD_LINK_TTL_DAYS = int(os.getenv("DOWNLOAD_LINK_TTL_DAYS", "30"))

    # Maximum accepted size for a manual .eml upload.
    MAX_EML_UPLOAD_MB = int(os.getenv("MAX_EML_UPLOAD_MB", "25"))
    AUDIT_RETENTION_DAYS = int(os.getenv("AUDIT_RETENTION_DAYS", "90"))
    DOWNLOAD_RATE_LIMIT_PER_MINUTE = int(os.getenv("DOWNLOAD_RATE_LIMIT_PER_MINUTE", "30"))
    SYNC_PAUSE_LOAD = float(os.getenv("SYNC_PAUSE_LOAD", "16"))
    SYNC_MESSAGE_DELAY_SECONDS = float(os.getenv("SYNC_MESSAGE_DELAY_SECONDS", "0.2"))

    # Production beta (Route A) + support FAB.
    SUPPORT_EMAIL = os.getenv("SUPPORT_EMAIL", "aldo@usful.be")
    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
    TENANT_QUOTA_GB = float(os.getenv("TENANT_QUOTA_GB", "20"))
    BETA_INVITE_ONLY = os.getenv("BETA_INVITE_ONLY", "true").lower() == "true"

    @classmethod
    def ensure_dirs(cls) -> None:
        (cls.STORAGE_ROOT / "users").mkdir(parents=True, exist_ok=True)

    @classmethod
    def validate(cls) -> None:
        problems = []
        if not cls.USER_MASTER_KEY:
            problems.append("USER_MASTER_KEY is not set")
        if not cls.SIGNING_SECRET:
            problems.append("SIGNING_SECRET is not set")
        if problems:
            raise RuntimeError("Refusing to start: " + "; ".join(problems))
        cls.ensure_dirs()


settings = Settings()