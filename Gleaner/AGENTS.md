# Gleaner — multi-tenant Gmail attachment service

**Part of the monorepo.** See [../AGENTS.md](../AGENTS.md) for repo-wide context.

## OVERVIEW

FastAPI service (Python 3.12) that lets a user sign in with Google, search **their own** Gmail for large attachments, copy them into encrypted per-tenant storage, replace the original mail with a small copy containing a signed download link, and trash the original. It is the Python successor to the archived Apps Script AttachmentCleaner (see [../99_ARCHIVE/AGENTS.md](../99_ARCHIVE/AGENTS.md)).

- App: `app/main.py` (`FastAPI(title="Gleaner", version="3.1.0")`)
- Public host: `https://gleaner.aldof.duckdns.org/`
- Storage: `STORAGE_ROOT`, default `/data/gmail-attachments` (PVC)
- Feature-level details, env matrix and OAuth prerequisites: [README.md](README.md)

## QUICK START

```bash
cd Gleaner
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload          # http://localhost:8000

pytest -q --ignore=tests/e2e        # 90 passed; plain pytest adds 2 live-server errors
```

- In this workspace the populated venv is `venv/` (not `.venv/`): use `venv/bin/python -m pytest -q --ignore=tests/e2e`.
- `app/main.py` calls `settings.validate()` at import, so the app **refuses to start** without `USER_MASTER_KEY` and `SIGNING_SECRET`. `.env` is not loaded automatically (`docker-compose.yml` passes env vars explicitly).
- Docker: `docker build -t gleaner-webhook:v11 .` (runs as UID 1000, listens on 8000, `/health`). Local stack: `docker-compose.yml`.
- Helm: the chart is **not in this repo** — it lives in the external `08-infra-k3s` chart `gleaner-webhook`. (`Gleaner/helm/` was removed.)

## ARCHITECTURE

```
Gleaner/
├── app/
│   ├── main.py            # composition only: validate settings, load users, include routers
│   ├── config.py          # Settings from env + PROCESSED_LABEL="bijlagen-verwerkt"
│   ├── crypto.py          # tenant_hash + HKDF/Fernet per-tenant keys
│   ├── users.py           # users.json registry, bearer tokens stored as SHA-256
│   ├── storage.py         # encrypted zips/meta/.eml under STORAGE_ROOT/users/<tenant_hash>/
│   ├── deps.py            # templates, expiring HMAC download URLs, require_user/admin
│   ├── auth.py             # Google OAuth URL/exchange, signed state + session cookie
│   ├── google_tokens.py    # encrypted refresh-token store
│   ├── settings_store.py   # encrypted per-user sync settings (30 d / 10 MB defaults)
│   ├── gmail_service.py    # httpx-only Gmail REST client
│   ├── mime.py             # stdlib email parse + rewrite-without-attachments
│   ├── sync.py             # one manual sync run, per-message error isolation
│   ├── emailer.py          # SMTP notification (mocked when SMTP_HOST=localhost)
│   ├── routers/            # HTTP surface (see routers/AGENTS.md)
│   └── templates/          # Dutch login.html + dashboard.html
├── tests/                  # pytest + Playwright e2e
├── scripts/migrate_legacy.py · scripts/cleanup_expired.py · scripts/rotate_key.py
├── Dockerfile · docker-compose.yml · pytest.ini · requirements.txt
```

## REQUEST FLOWS

**Login**
`/` (no cookie) → 302 `/login?next=%2F` → "Inloggen met Google" → `/auth/google/start` (signed `state` + nonce cookie, 10 min TTL) → Google consent (`gmail.modify`, `access_type=offline`, `prompt=consent`) → `/auth/google/callback` (state/nonce verified, token exchange, id_token verified via tokeninfo) → encrypted refresh token + `gleaner_session` cookie (24 h) → back to `state`.

**Manual sync** (`POST /api/gmail/sync`, session)
`sync_user()` → retention cleanup → settings → `has:attachment larger:{MB}M older_than:{days}d -label:bijlagen-verwerkt` → per message: `get_message` (`raw` + real `threadId`) → idempotency check against saved `messageId` → `parse_message` → `save_email` (zip + `.eml` + meta, all encrypted) → rewrite body with signed download URL, preserve `Message-ID`/`In-Reply-To`/`References` → insert into the **same thread** with label `bijlagen-verwerkt` → trash original → best-effort SMTP mail. Response: `{processed, skipped, errors, query}`. The route rate-limits to one run per `SYNC_COOLDOWN_SECONDS` (429 + `Retry-After`).

**Download**
`GET /download/{tenant}/{id}?sig=&exp=` — HMAC-SHA256 over `tenant:id:exp`, no session; decrypts with the tenant hash. Links expire after `DOWNLOAD_LINK_TTL_DAYS` (default 30, `0` = never) and legacy `?sig=`-only links stay valid. Session/bearer APIs return JSON errors; browser pages redirect to `/login`.

## NON-NEGOTIABLE INVARIANTS

- All storage goes through `app/storage.py` with a `user_id`; filenames come from `tenant_hash(user_id)`, never from request input.
- All attachment data, refresh tokens and sync settings under `STORAGE_ROOT` are Fernet-encrypted (`users.json` is plaintext but contains only user ids and SHA-256 token hashes). Never write payload plaintext, never log refresh/access tokens.
- `GmailAuthError` → HTTP **428** (re-auth needed); `GmailForbidden` → **403**.
- A mail failure must not fail a successful sync; one bad message must not abort the run.
- Keep `app/main.py` composition-only; add routes to the owning `app/routers/*.py`.
- Preserve threading headers when rewriting mail, or conversations split.

## ANTI-PATTERNS

- Do NOT re-enable AttachmentCleaner's time trigger while Python sync is in use (double processing; same label).
- Do NOT base64-encode or decrypt storage outside `storage.py`/`crypto.py`.
- Do NOT derive a filesystem path from a URL path/query parameter (path traversal).
- Do NOT add SDKs for Gmail — the client is deliberately `httpx` only.
- Do NOT trust an `id_token` without the tokeninfo + audience check.
- Do NOT commit real secrets; `.env` is gitignored and k8s secrets live in `gleaner-webhook-secrets`.

## PITFALLS

- OAuth app in **Testing**: `gmail.modify` is restricted, only allow-listed test users can grant it, and refresh tokens expire after **7 days** — background sync needs publishing/verification or periodic re-consent.
- pytest includes `tests/e2e/test_sync_flow.py`, which expects a live server/test user; without one it reports 2 **errors** (not failures). Use `pytest -q --ignore=tests/e2e` for unit-only runs (this is what CI runs).
- Playwright e2e needs its own deps; `package.json` in `Gleaner/` is gitignored, so `npx playwright` must be installed ad hoc. The config now resolves paths relative to itself and honours `E2E_PYTHON`.
- `scripts/rotate_key.py` exists but is **offline and destructive**: stop the deployment, run it with `OLD_USER_MASTER_KEY` + `NEW_USER_MASTER_KEY` (dry-run first), then update the Secret. `USER_KEY_SALT` must stay unchanged.
- `scripts/cleanup_expired.py` is the only way to apply `RETENTION_DAYS` to *all* users; the app also runs it for the current user at the start of a manual sync.
- `app/config.py` binds `STORAGE_ROOT` at import; tests must reload modules (see `tests/AGENTS.md`).
- CI for this service is `.github/workflows/gleaner.yml` (`pytest -q --ignore=tests/e2e`), separate from the GAS workflows.


## 2026-12-16 improvement run (phases 0-5)
- Rewritten mail keeps the original Date as Gmail internalDate
  (`internalDateSource=dateHeader`), full original text/HTML/inline/small
  attachments, download note at the END. Only archived parts are removed.
- Dedupe on Gmail id + RFC822 Message-ID, per-user sync lock, protected
  mail (`-is:starred -is:important`) never touched, hash-verify archive
  before trashing the original.
- Notifications: ONE summary to the owner only, no subjects/links, explicit
  "nothing re-sent". Never mail the original sender/recipients.
- Library after login: search/filter/sort/bulk, detail, Gmail deep link
  (`rfc822msgid:`) + in-app .eml view, undo, link revoke/rotate/
  login-required (revoked=410), export, consent revoke, account delete.
- Sync UX: metadata-only candidates (10-min in-memory cache), date slider +
  histogram + presets + date fields, goal "maak x GB vrij", sort
  oldest/largest/newest, dry-run selection, background job progress/cancel.
- Privacy/security gate per phase: docs/PRIVACY.md, /privacy page, audit
  90d without content, log redaction, security headers, rate-limited
  downloads. OAuth publishing needs paid CASA -> stays Testing, UI warns
  before 7-day token expiry.
- Backup: scripts/backup_storage.py (ciphertext + hash manifest, tombstones).

## 2026-12-16 production beta (v3.2.0, image v17)
- Route A closed beta -> B self-hosted, AGPL-3.0. Anonymous `/` = landing
  (nl/en, before/after, FAQ, waitlist encrypted), `/demo` pretend mailbox,
  `/terms`, `/status`. Dashboard stays session-only at `/dashboard/`.
- Support FAB on landing/login/dashboard -> POST /api/support -> mail to
  SUPPORT_EMAIL (aldo@usful.be) + Telegram notice (ticket id only) when
  TELEGRAM_BOT_TOKEN+TELEGRAM_CHAT_ID set. Audit/funnel: no content/PII.
- Material Web vendored app/static/vendor (Apache-2.0), no CDN/trackers.
- TENANT_QUOTA_GB default 20 enforced before sync.
- Self-host: docs/SELF_HOSTING.md, .env.example, docker compose.
  Beta playbook + invite + blog draft: docs/BETA.md.
- gleaner.usful.be ingress+cert ready on Pi; waiting DNS CNAME at zxcs
  + Google redirect URI. PUBLIC_BASE_URL stays duckdns until then.
