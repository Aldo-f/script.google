# Gleaner Webhook — multi-tenant, encrypted

FastAPI service that receives Gmail attachments from per-user Apps Script
instances, encrypts them with a per-tenant key, stores them on a PVC, decrypts
on demand, and emails a signed download link.

It exists so Gmail attachments can be removed from mailboxes without losing
access to them. Archive payloads on the server (the ZIP and its `meta.json`)
are always encrypted; the server performs the decryption when a valid
download or owner API request is made. The user registry, `users.json`, is
the exception — see "Encryption at rest" below.

## Security model

| Surface | Auth | Scope |
|---|---|---|
| `POST /webhook/gmail-attachments` | `Authorization: Bearer <user token>` | that user's tenant |
| `GET /download/{tenant}/{id}?sig=&exp=` | HMAC-SHA256 over `tenant:id:exp` | one item, until expiry/revocation |
| `GET /api/downloads*` | Bearer token or signed session cookie | that user's tenant |
| `POST /api/downloads/{id}/revoke` | owner token/session | blocks that capability link |
| `DELETE /api/downloads/{id}` | owner token/session | deletes that tenant item |
| `/admin/users` | `Authorization: Bearer <ADMIN_TOKEN>` | global |
| `POST /admin/users/{id}/revoke` | admin token | revoke a user and every token/session |
| `POST /admin/users/{id}/rotate-token` | admin token | issue a new token, invalidating the old one |
| `/login`, `/`, `/admin` (HTML UI) | token / admin-token session + CSRF | same scopes as above |

A signed download link is a capability: a receiver to whom the owner forwards
it can download that one item without logging in. Listing, deleting, and
revoking always require the owner.

Tenants cannot see each other's data: paths are `STORAGE_ROOT/users/<tenant_hash>/`,
where `tenant_hash = sha256(user_id)[:32]`. Only `sha256(token)` is persisted in
`users.json`; plaintext tokens are never stored.

## Web UI

A responsive, Google Material–style interface is served from Jinja2 templates
in `app/templates/`, with local assets in `app/static/`:

- **`/login`** — one token field, clear errors, show/hide toggle.
- **`/`** — owner dashboard: item count and size, client-side search, cards on
  mobile and a table-like list on desktop. Each item has a primary **Download**
  button plus **Revoke link** and **Delete** (confirmed in a dialog).
- **`/admin`** — admin sign-in, create users, rotate tokens, revoke users. New
  tokens are displayed once. The `/admin/users` API remains for scripting.
- **Error pages** — expired, tampered or revoked links get a friendly page with
  a sign-in button for browsers and JSON for API clients.

Downloads stay direct: the signed link returns the ZIP immediately, so a
receiver who opens a forwarded link needs no account. Material Web Components
are pinned to `@material/web@2.5.0` and self-hosted as a bundle under
`app/static/vendor/` (with the subset Material Symbols icon font), so the UI
loads no third-party code; native HTML controls remain usable if the bundle
fails to load. Rebuild via `scripts/build-vendor.mjs` — see
`app/static/vendor/README.md`. Session cookies
are HttpOnly/SameSite=Lax (Secure unless `SECURE_COOKIES=false`), and all
state-changing forms require a signed CSRF token.

## Encryption at rest

Both the ZIP and `meta.json` are Fernet-encrypted:

```text
key = HKDF-SHA256(
    USER_MASTER_KEY,
    salt = USER_KEY_SALT,
    info = "<tenant_hash>:v1"
)
ciphertext = "GLEANER-v1:" + Fernet(key).encrypt(plaintext)
```

The version is fixed; there is no rotation machinery and no legacy-data
migration, with one exception: the legacy plaintext notification outbox
described below is migrated to its encrypted form on first load.
The server decrypts archive payloads in memory; no plaintext attachment or
archive metadata is written to the PVC. The notification outbox
(`notification-outbox.json.enc`, purpose-bound HKDF info
`notification-outbox:v1`) is encrypted the same way, because download ids
embed email subjects; a legacy plaintext `notification-outbox.json` is
migrated to the encrypted file and removed on first load. Changing `USER_KEY_SALT` or losing
`USER_MASTER_KEY` makes existing ciphertext unreadable, so back up
`USER_MASTER_KEY` before enabling uploads.

`STORAGE_ROOT/users.json` is **not** encrypted. It is a plaintext registry
(written with mode `0600`) holding, per user: `user_id` (the owner's email),
`token_sha256` (hash only — plaintext tokens are never stored), `created`,
`revoked`, and `revoked_downloads`. It contains no attachment content, subject
or sender, but the list of registered owner emails is readable to anyone who
can read the PVC.

## Environment

| Variable | Required | Purpose |
|---|---|---|
| `USER_MASTER_KEY` | yes | root key for per-tenant derivation (hex or base64, ≥16 bytes) |
| `SIGNING_SECRET` | yes | HMAC for download links, sessions and CSRF tokens; **minimum 16 characters** |
| `ADMIN_TOKEN` | yes | protects `/admin/users` |
| `PUBLIC_BASE_URL` | yes | absolute http(s) prefix for emailed links; no usable default in production |
| `SMTP_HOST` | for real delivery | SMTP relay host. **Empty = mock/dev mode: no email is sent**; only the recipient is logged, never the signed link. `localhost` is a real relay attempt, not mock mode |
| `SMTP_FROM` | for real delivery | notification sender address |
| `USER_KEY_SALT` | no (recommended) | HKDF salt, default `gleaner-v1`; set it before first upload — changing it invalidates ciphertext |
| `STORAGE_ROOT` | no | PVC mount, default `/data/gmail-attachments` |
| `DOWNLOAD_TTL_HOURS` | no | signed-link lifetime, default `168` (7 days); `0` = never |
| `RETENTION_DAYS` | no | purge old items, default `0` = never |
| `SECURE_COOKIES` | no | set `Secure` on session cookies, default `true` |
| `SMTP_PORT` | no | default `25` |
| `SMTP_TLS` | no | default `false`; when `true`, STARTTLS with mandatory certificate + hostname verification (private-CA/self-signed relays will not deliver). **Required (`true`) when `SMTP_USER`/`SMTP_PASSWORD` are set** |
| `SMTP_USER`, `SMTP_PASSWORD` | no | SMTP auth, only if the relay requires it; requires `SMTP_TLS=true`, otherwise every send is refused |
| `SMTP_FROM_NAME` | no | notification sender display name, default `Gleaner` |

The service refuses to start if a required value is missing, too short
(`SIGNING_SECRET` < 16 characters) or still a placeholder like
`change-me-in-production`. `SMTP_HOST`/`SMTP_FROM` are required for real
email delivery; leaving `SMTP_HOST` empty is the explicit mock/dev mode.

## Local test

```bash
pip install -r requirements-dev.txt   # runtime deps + pytest/httpx
python3 -m pytest -q
```

## API example

```bash
ADMIN=... 
TOKEN=$(curl -fsS -X POST http://localhost:8000/admin/users \
  -H "Authorization: Bearer $ADMIN" -H 'Content-Type: application/json' \
  -d '{"user_id":"alice@example.com"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')

curl -fsS -X POST http://localhost:8000/webhook/gmail-attachments \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"threadId":"t1","messageId":"m1234567890","subject":"Test",
       "from":"Alice <alice@example.com>","date":"2026-01-02T10:00:00Z",
       "attachments":[{"filename":"a.txt","mimeType":"text/plain","base64Data":"aGVsbG8="}]}'
```

The response contains `downloadUrl`, `zipSize`, `attachmentCount`, and
`downloadId`. `downloadUrl` is emailed to the registered owner (or to the
optional `notifyEmail` in the payload); the owner may forward it. Links expire
after `DOWNLOAD_TTL_HOURS` and can be blocked with
`POST /api/downloads/{download_id}/revoke` without deleting the encrypted files.
