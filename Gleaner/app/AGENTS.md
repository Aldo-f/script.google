# Gleaner / app — Python modules

**Part of the Gleaner FastAPI service.** See [Gleaner/AGENTS.md](../AGENTS.md) and the [root AGENTS.md](../../AGENTS.md).

## MODULE MAP

| Module | Responsibility | Key entry points |
|---|---|---|
| `main.py` | Composition only: `settings.validate()`, `user_store.load()`, include routers | `app` |
| `config.py` | Env-backed `Settings`, `PROCESSED_LABEL`, `validate()` | `settings` |
| `crypto.py` | `tenant_hash()` (SHA-256, 128-bit hex) + HKDF-SHA256 → Fernet | `encrypt_bytes`, `decrypt_bytes`, `decrypt_bytes_for_hash` |
| `users.py` | `users.json` registry; bearer tokens stored only as SHA-256 | `user_store.add_user/rotate_token/user_id_for_token` |
| `storage.py` | Tenant dirs, encrypted ZIP + `meta.json.enc` + optional `original.eml.enc`; retention + idempotency helpers | `save_email`, `list_items`, `read_zip(_by_hash)`, `read_eml`, `delete_item`, `message_already_saved`, `cleanup_expired` |
| `deps.py` | Jinja templates, expiring signed download URLs, auth dependencies | `download_url`, `sign_download`, `verify_download`, `require_user`, `require_admin` |
| `auth.py` | Google OAuth URL/exchange; signed `state` with nonce + TTL; signed session cookie | `google_auth_url`, `exchange_google_code`, `sign_state`, `read_state_full`, `read_session`, `current_session_user` |
| `google_tokens.py` | Encrypted refresh-token store (`google_tokens/<tenant_hash>.enc`) | `google_token_store.get/save/has_token/delete` |
| `settings_store.py` | Encrypted sync prefs; clamps 1–3650 days / 1–1024 MB, defaults 30 d / 10 MB | `user_settings_store.get/save` |
| `gmail_service.py` | Gmail REST via `httpx`; refresh token → access token | `GmailService.search/get_message/get_raw/get_or_create_label/insert_rewritten/trash`, `build_query` |
| `mime.py` | stdlib `email` parsing + rebuild without attachments | `parse_message`, `rewrite_without_attachments` |
| `sync.py` | Orchestrates one manual run; per-message error isolation | `sync_user`, `has_gmail_connection` |
| `emailer.py` | SMTP notification; prints `[EMAIL-MOCK]` when `SMTP_HOST` is localhost | `send_download_email` |
| `templates/` | Dutch `login.html` (public) + `dashboard.html` (session) | — |

## CONVENTIONS

- **Tenant identity:** `tenant_hash(user_id)` is the public/on-disk id; only `tenant_hash` may appear in filesystem paths and download URLs.
- **Atomic writes:** write to `*.tmp` then `Path.replace()` (see `settings_store`, `google_tokens`, `users`).
- **Encryption boundary:** `crypto.py` only. Storage functions take `user_id`; the signed-download path takes a `tenant` hash and calls `decrypt_bytes_for_hash`.
- **Auth dependencies:** session via `current_session_user(request)`; API tokens via `Depends(require_user)`; admin via `Depends(require_admin)`; per-file links via `verify_download`.
- **Error types:** `GmailAuthError` (re-auth, HTTP 428) and `GmailForbidden` (HTTP 403) are the only Gmail errors the router translates; everything else becomes 500.
- **Settings are import-time constants.** `storage`, `users`, `google_tokens`, `settings_store` bind `settings.STORAGE_ROOT` when imported. If you change it at runtime (tests), reload all dependent modules in order.
- **Mail rewriting:** keep `Message-ID`, `In-Reply-To`, `References`, `From/To/Cc/Reply-To`, `Subject`, `Date`; only strip attachments and add the download note. Insert the rewritten message with the **real `threadId`** from `messages.get`, never the message id — otherwise Gmail splits the conversation.

## ANTI-PATTERNS

- Do NOT import router modules from each other; shared helpers belong in `deps.py`/`auth.py`.
- Do NOT build a `Path` from `download_id`, `tenant`, or any request string without going through `storage.py` validation (`tenant_hash` + existing-dir checks).
- Do NOT store a plaintext refresh token, settings JSON, ZIP, `.eml`, or meta file under `STORAGE_ROOT`.
- Do NOT log token values, signed URLs with signatures, or full email bodies.
- Do NOT add synchronous blocking network calls inside request handlers beyond the existing short-timeout `httpx`/`smtplib` usage.
- Do NOT change `PROCESSED_LABEL` (`bijlagen-verwerkt`) casually: both Gleaner and the archived AttachmentCleaner use it as the idempotency marker.

## PITFALLS

- `settings.validate()` runs at import of `main.py`; missing env vars raise before the server starts.
- `read_zip_by_hash(tenant, ...)` trusts the caller to have verified the signature first — never call it without `verify_download`.
- `save_email` derives `download_id` from date/subject/message-id and appends `_1`, `_2` on collision; do not assume `download_id == message_id`.
- `parse_message` returns `None` when no attachment meets the size floor; callers must handle `None`.
- `sync_user` deliberately swallows SMTP errors and per-message exceptions; only `GmailAuthError` aborts.
- `sync_user` runs `cleanup_expired(user_id)` and skips messages already present on disk (`message_already_saved`), so a retry after a successful save + failed trash does not duplicate the backup.
- Signed download links carry `exp`; `DOWNLOAD_LINK_TTL_DAYS=0` falls back to legacy no-expiry signatures. Do not change `verify_download` to ignore `exp`.
