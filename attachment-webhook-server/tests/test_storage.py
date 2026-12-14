import importlib
import json

import pytest


@pytest.fixture
def storage(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("USER_MASTER_KEY", "ab" * 32)
    monkeypatch.setenv("USER_KEY_SALT", "s")
    monkeypatch.setenv("SIGNING_SECRET", "test-signing-secret")
    monkeypatch.setenv("ADMIN_TOKEN", "admin-secret")
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("SMTP_HOST", "")  # explicit mock mode
    for mod in ("app.config", "app.crypto", "app.users", "app.storage"):
        importlib.reload(importlib.import_module(mod))
    cfg = importlib.import_module("app.config")
    cfg.settings.ensure_dirs()
    return importlib.import_module("app.storage")


def _payload(storage, message_id="m1234567890", subject="Test Subject",
             base64_data="aGVsbG8gd29ybGQ="):
    return storage.WebhookPayload(
        threadId="t1",
        messageId=message_id,
        subject=subject,
        date="2026-01-02T10:00:00Z",
        attachments=[
            storage.AttachmentIn(
                filename="report.pdf",
                mimeType="application/pdf",
                base64Data=base64_data,  # default: b"hello world"
            )
        ],
        **{"from": "Alice <alice@example.com>"},
    )


def test_save_is_encrypted_on_disk(storage, tmp_path):
    dl = storage.save_email("alice@example.com", _payload(storage))
    tdir = tmp_path / "users" / storage.tenant_hash("alice@example.com") / dl.download_id
    assert (tdir / f"{dl.download_id}-attachments.zip.enc").exists()
    assert (tdir / "meta.json.enc").exists()
    # no plaintext zip or meta anywhere
    assert not list(tdir.glob("*.zip"))
    assert not (tdir / "meta.json").exists()
    raw = (tdir / f"{dl.download_id}-attachments.zip.enc").read_bytes()
    assert raw.startswith(b"GLEANER-v1:")
    assert b"PK" not in raw[:4]  # not a plain zip header
    # Neither the plaintext attachment bytes nor its filename (which a plain
    # zip stores in its local header) may appear in the ciphertext.
    assert b"hello world" not in raw
    assert b"report.pdf" not in raw


def test_encrypted_files_have_owner_only_permissions(storage, tmp_path):
    dl = storage.save_email("alice@example.com", _payload(storage))
    tdir = tmp_path / "users" / storage.tenant_hash("alice@example.com") / dl.download_id
    for name in (f"{dl.download_id}-attachments.zip.enc", "meta.json.enc"):
        assert (tdir / name).stat().st_mode & 0o777 == 0o600


def test_read_roundtrip(storage):
    dl = storage.save_email("alice@example.com", _payload(storage))
    blob = storage.read_zip("alice@example.com", dl.download_id)
    assert blob[:2] == b"PK"
    import io, zipfile
    zf = zipfile.ZipFile(io.BytesIO(blob))
    assert zf.namelist() == ["report.pdf"]
    assert zf.read("report.pdf") == b"hello world"


def test_isolation_between_users(storage):
    dl = storage.save_email("alice@example.com", _payload(storage))
    assert storage.list_items("bob@example.com") == []
    assert storage.list_items("alice@example.com")[0].download_id == dl.download_id
    with pytest.raises(FileNotFoundError):
        storage.read_zip("bob@example.com", dl.download_id)


def test_list_items_returns_metadata(storage):
    storage.save_email("alice@example.com", _payload(storage))
    items = storage.list_items("alice@example.com")
    assert len(items) == 1
    assert items[0].subject == "Test Subject"
    assert items[0].sender == "Alice <alice@example.com>"
    assert items[0].attachment_count == 1


def test_path_traversal_and_unsafe_ids_rejected(storage):
    with pytest.raises(ValueError):
        storage.validate_tenant("../" + "a" * 32)
    with pytest.raises(ValueError):
        storage.validate_tenant("A" * 32)
    for bad in ("../evil", "/etc/passwd", "a/b", "a\\b", "..", "a..b", ""):
        with pytest.raises(ValueError):
            storage.validate_download_id(bad)
    with pytest.raises(ValueError):
        storage.read_zip_by_hash("a" * 32, "../outside")
    with pytest.raises(ValueError):
        storage.read_zip_by_hash("not-a-tenant", "item")


def test_purge_expired_uses_encrypted_metadata(storage, tmp_path):
    import app.crypto as crypto_mod
    import app.users as users_mod

    users_mod.user_store.add_user("alice@example.com")
    dl = storage.save_email("alice@example.com", _payload(storage))
    tenant = storage.tenant_hash("alice@example.com")
    item_dir = tmp_path / "users" / tenant / dl.download_id

    assert storage.purge_expired(0) == []
    assert item_dir.is_dir()

    meta_path = item_dir / "meta.json.enc"
    meta = json.loads(crypto_mod.decrypt_bytes(meta_path.read_bytes(), "alice@example.com"))
    meta["createdAt"] = "2000-01-01T00:00:00"
    storage._atomic_write(
        meta_path,
        crypto_mod.encrypt_bytes(json.dumps(meta).encode(), "alice@example.com"),
    )

    removed = storage.purge_expired(1)
    assert removed == [f"{tenant}/{dl.download_id}"]
    assert not item_dir.exists()


def test_subject_with_consecutive_dots_saves(storage):
    dl = storage.save_email(
        "alice@example.com",
        _payload(storage, subject="Wait... what.. really...."),
    )
    assert ".." not in dl.download_id
    assert storage.list_items("alice@example.com")[0].download_id == dl.download_id


def test_save_is_idempotent_per_message_id(storage):
    first = storage.save_email("alice@example.com", _payload(storage))
    retry = storage.save_email("alice@example.com", _payload(storage))
    assert retry.download_id == first.download_id
    assert retry.duplicate is True
    assert len(storage.list_items("alice@example.com")) == 1
    # A different message with the same subject still gets its own archive.
    other = storage.save_email(
        "alice@example.com", _payload(storage, message_id="m9999999999")
    )
    assert other.download_id != first.download_id
    assert other.duplicate is False
    assert len(storage.list_items("alice@example.com")) == 2


def test_invalid_base64_rejected_without_orphan_dir(storage, tmp_path):
    with pytest.raises(ValueError, match="invalid base64"):
        storage.save_email(
            "alice@example.com",
            _payload(storage, base64_data="aGVsbG8*not-base64*"),
        )
    tenant = storage.tenant_hash("alice@example.com")
    tenant_path = tmp_path / "users" / tenant
    assert not tenant_path.exists() or list(tenant_path.iterdir()) == []


def test_failed_write_leaves_no_orphan_dir(storage, tmp_path, monkeypatch):
    real_write = storage.atomic_write
    calls = {"n": 0}

    def flaky(path, data):
        calls["n"] += 1
        if calls["n"] == 2:  # meta write fails after the zip was written
            raise OSError("disk full")
        return real_write(path, data)

    monkeypatch.setattr(storage, "atomic_write", flaky)
    with pytest.raises(OSError):
        storage.save_email("alice@example.com", _payload(storage))
    tenant = storage.tenant_hash("alice@example.com")
    assert list((tmp_path / "users" / tenant).iterdir()) == []


def test_attachment_bytes_recorded(storage):
    dl = storage.save_email("alice@example.com", _payload(storage))
    assert dl.attachment_bytes == len(b"hello world")
    item = storage.list_items("alice@example.com")[0]
    assert item.attachment_bytes == len(b"hello world")
    meta = storage.read_meta_by_hash(
        storage.tenant_hash("alice@example.com"), dl.download_id
    )
    assert meta["attachmentBytes"] == len(b"hello world")


def test_notification_outbox_roundtrip(storage, tmp_path):
    tenant = storage.tenant_hash("alice@example.com")
    storage.enqueue_notification(tenant, "some-item")
    storage.enqueue_notification(tenant, "some-item")  # deduplicated
    pending = storage.pending_notifications()
    assert len(pending) == 1
    assert pending[0]["download_id"] == "some-item"
    assert storage.record_notification_attempt(tenant, "some-item", 60) == 1
    assert storage.pending_notifications()[0]["attempts"] == 1
    storage.remove_notification(tenant, "some-item")
    assert storage.pending_notifications() == []
    assert (tmp_path / "notification-outbox.json.enc").exists()
    assert not (tmp_path / "notification-outbox.json").exists()
    assert b"some-item" not in (tmp_path / "notification-outbox.json.enc").read_bytes()


def test_purge_removes_old_orphan_dirs(storage, tmp_path):
    import os
    import time

    import app.users as users_mod

    users_mod.user_store.add_user("alice@example.com")
    tenant = storage.tenant_hash("alice@example.com")
    orphan = tmp_path / "users" / tenant / "orphan-item"
    orphan.mkdir(parents=True)
    old = time.time() - 10 * 86400
    os.utime(orphan, (old, old))
    removed = storage.purge_expired(1)
    assert removed == [f"{tenant}/orphan-item"]
    assert not orphan.exists()


def test_save_collision_never_deletes_existing_archive(storage, tmp_path):
    """A pre-existing item dir (another process won the id) is left intact
    and the new save lands under the next suffix instead of deleting it."""
    first = storage.save_email("alice@example.com", _payload(storage, message_id="m1111111111"))
    tenant = storage.tenant_hash("alice@example.com")
    winner_dir = tmp_path / "users" / tenant / first.download_id
    winner_zip = (winner_dir / f"{first.download_id}-attachments.zip.enc").read_bytes()
    second = storage.save_email(
        "alice@example.com", _payload(storage, message_id="m1111111111x")
    )
    assert second.download_id != first.download_id
    assert (winner_dir / f"{first.download_id}-attachments.zip.enc").read_bytes() == winner_zip
    assert storage.read_zip("alice@example.com", first.download_id)
    assert storage.read_zip("alice@example.com", second.download_id)


def test_outbox_claim_is_exclusive_and_released_on_attempt(storage):
    tenant = storage.tenant_hash("alice@example.com")
    storage.enqueue_notification(tenant, "item-1")
    assert storage.claim_notification(tenant, "item-1") is True
    assert storage.claim_notification(tenant, "item-1") is False
    assert storage.record_notification_attempt(tenant, "item-1", 60) == 1
    assert storage.claim_notification(tenant, "item-1") is True
    assert storage.claim_notification(tenant, "missing") is False


def test_legacy_plaintext_outbox_is_migrated_and_removed(storage, tmp_path):
    import json as _json

    tenant = storage.tenant_hash("alice@example.com")
    legacy = tmp_path / "notification-outbox.json"
    legacy.write_text(_json.dumps({"pending": [{
        "tenant": tenant, "download_id": "2026-01-02 - Secret Subject - abc",
        "attempts": 0, "created_at": "2026-01-02T10:00:00",
        "next_attempt_at": "2026-01-02T10:00:00",
    }]}))
    pending = storage.pending_notifications()
    assert len(pending) == 1
    assert not legacy.exists()
    enc = (tmp_path / "notification-outbox.json.enc").read_bytes()
    assert b"Secret Subject" not in enc


def test_legacy_outbox_removed_when_encrypted_already_exists(storage, tmp_path):
    """Crash after writing .enc but before unlinking plaintext: the next
    successful encrypted load must clean up the legacy file."""
    import json as _json

    tenant = storage.tenant_hash("alice@example.com")
    storage.enqueue_notification(tenant, "item-1")
    legacy = tmp_path / "notification-outbox.json"
    legacy.write_text(_json.dumps({"pending": [{
        "tenant": tenant, "download_id": "2026-01-02 - Secret Subject - abc",
    }]}))
    pending = storage.pending_notifications()
    assert [e["download_id"] for e in pending] == ["item-1"]
    assert not legacy.exists()


def test_unreadable_encrypted_outbox_is_quarantined_not_overwritten(storage, tmp_path):
    tenant = storage.tenant_hash("alice@example.com")
    enc = tmp_path / "notification-outbox.json.enc"
    enc.write_bytes(b"GLEANER-v1:not-decryptable")
    storage.enqueue_notification(tenant, "item-1")
    quarantined = list(tmp_path.glob("notification-outbox.json.enc.unreadable-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_bytes() == b"GLEANER-v1:not-decryptable"
    assert [e["download_id"] for e in storage.pending_notifications()] == ["item-1"]


def test_unreadable_legacy_outbox_is_quarantined_not_deleted(storage, tmp_path):
    legacy = tmp_path / "notification-outbox.json"
    legacy.write_bytes(b"{not json")
    assert storage.pending_notifications() == []
    quarantined = list(tmp_path.glob("notification-outbox.json.unreadable-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_bytes() == b"{not json"
