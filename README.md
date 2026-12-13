# Gmail scripts + Gleaner

This repo contains three Google Apps Script projects and the self-hosted webhook that powers Gleaner:

| Component | Purpose |
|---|---|
| `LabelReminder/` | AI-generated reminders for threads labelled `remind-every/*` |
| `FollowUpReminder/` | AWV follow-up digests and escalations |
| `AttachmentCleaner/` | Removes large attachments from Gmail and archives them in Gleaner |
| `attachment-webhook-server/` | Multi-tenant, encrypted attachment store with signed download links |

The primary goal of Gleaner is **freeing Google account storage**: large attachments are uploaded once, the email is replaced by a small attachment-free copy containing a download link, and the heavy original is permanently deleted.

## Architecture

```text
Gmail (large attachment)
  → AttachmentCleaner (hourly Apps Script trigger, under the owner's Google account)
      → POST /webhook/gmail-attachments  [Bearer WEBHOOK_TOKEN]
      → Gleaner webhook encrypts with a per-tenant key and stores on PVC
      → webhook emails a signed download link to the owner
      → Apps Script inserts a small rewritten email with the link
      → Apps Script permanently deletes the original message
  → owner opens the dashboard or forwards the signed link to a receiver
```

Files on the webhook server are Fernet-encrypted with a key derived per tenant from `USER_MASTER_KEY` (fixed `GLEANER-v1:` envelope; HKDF info `<tenant_hash>:v1`). The server decrypts on download; there is no browser-side encryption. Signed download links are capability links: whoever holds a valid, unexpired, unrevoked link can download that one item. Listing, deleting, and revoking require the owner's token/session.

The archive is clean-slate: there is no legacy Drive backup, no `Rollback.gs`, and no migration script. The webhook is the only storage path.

## Quick start

### 1. Webhook server

```bash
cd attachment-webhook-server
pip install -r requirements-dev.txt   # runtime deps + pytest/httpx
python3 -m pytest -q
```

Required environment variables (the service refuses to start without them):

| Variable | Purpose |
|---|---|
| `USER_MASTER_KEY` | root key for per-tenant HKDF derivation (hex or base64, ≥16 bytes) |
| `SIGNING_SECRET` | HMAC for download links, sessions and CSRF tokens; minimum 16 characters |
| `ADMIN_TOKEN` | protects `/admin/users` |
| `PUBLIC_BASE_URL` | absolute http(s) public prefix for emailed links |
| `SMTP_HOST` + `SMTP_FROM` | required for real notification email delivery. Empty `SMTP_HOST` is mock/dev mode (no mail sent; recipient logged only, never the signed link); `localhost` is a real relay attempt, not mock |

Optional environment variables (all have defaults):

| Variable | Purpose |
|---|---|
| `USER_KEY_SALT` | HKDF salt (default `gleaner-v1`); set before first upload — changing it invalidates existing ciphertext |
| `STORAGE_ROOT` | PVC mount point (default `/data/gmail-attachments`) |
| `DOWNLOAD_TTL_HOURS` | signed-link lifetime (default 168; `0` = never) |
| `RETENTION_DAYS` | delete old items (default `0` = never) |
| `SECURE_COOKIES` | set `Secure` on session cookies (default true) |
| `SMTP_PORT` / `SMTP_TLS` / `SMTP_USER` / `SMTP_PASSWORD` / `SMTP_FROM_NAME` | relay port (25), STARTTLS (false; certificate + hostname verification mandatory when enabled, so private-CA/self-signed relays will not deliver), optional relay auth (**requires `SMTP_TLS=true`** — credentials are never sent without TLS), sender display name (`Gleaner`) |

Generate a user token:

```bash
curl -X POST https://gleaner.aldof.duckdns.org/admin/users \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"user_id":"you@example.com"}'
```

### 2. AttachmentCleaner

Set these in **Project Settings → Script Properties**:

- `WEBHOOK_TOKEN` — the token returned above.
- `GLEANER_NOTIFY_EMAIL` — optional; defaults to the active Google user.

Then:

```bash
npm run push:attachment             # from the repo root (the script cds for you)
cd AttachmentCleaner                # clasp run needs this project's .clasp.json
                                    # (the repo-root .clasp.json has no scriptId)
clasp run testWebhookPayload        # verify token + payload shape
clasp run dryRun                    # non-mutating preview
clasp run processAttachments        # real run: upload, rewrite, delete originals
clasp run setupTrigger              # hourly automation
```

Configuration lives in `AttachmentCleaner/Code.gs` (`CONFIG`). Important flags:

- `PERMANENTLY_DELETE_ORIGINAL: true` — actually reclaim Gmail storage.
- `TRASH_MESSAGES` — fallback when permanent deletion is disabled.
- `DRY_RUN` — makes **no** changes to Gmail.

## Web UI

`https://gleaner.aldof.duckdns.org/` is a responsive, Google Material–style site.

- **`/login`** — sign in with your personal Gleaner token (the same one in `WEBHOOK_TOKEN`).
- **`/`** — your archive dashboard: summary cards, search, and one clear action per item. **Download** is primary; **Revoke link** blocks a forwarded link without deleting the archive; **Delete** asks for confirmation. Cards become a compact list on phones.
- **`/admin`** — sign in with `ADMIN_TOKEN` to create users, rotate tokens and revoke access. New tokens are shown once, so copy them immediately.
- **Download links** go straight to the ZIP and need no login; expired or revoked links show a friendly error page.

The UI uses pinned Material Web Components (v2.5.0) loaded from a CDN, with plain HTML fallbacks if it is unavailable. Rendering happens in Jinja2 templates (`attachment-webhook-server/app/templates/`) with local CSS/JS in `app/static/`. State-changing forms carry signed CSRF tokens; subject and sender are always HTML-escaped.

## Validation

```bash
npm run validate
npm run test:webhook
```

CI (`.github/workflows/validate.yml`) runs `npm run validate`, the `.gs`
syntax/required-function checks (including the shared AI provider functions in
both reminder projects' local `AIProviders.gs` copies), and the webhook
pytest suite — the same suite `npm run test:webhook` runs locally, after
installing `attachment-webhook-server/requirements-dev.txt`.
