# Gleaner — Gmail attachments, Google login, multi-tenant encrypted storage

FastAPI service that lets a user sign in with Google, search their own Gmail for
mails with large attachments, copy those attachments into encrypted tenant
storage, and replace the original mail with a small copy containing a download
link. The legacy Apps Script webhook is still accepted but its time trigger is
paused (see "AttachmentCleaner" below).

## Login & website

`https://gleaner.aldof.duckdns.org/` shows a Dutch **login screen** with an
"Inloggen met Google" button. The flow is:

```
/ (no session) → 302 /login?next=%2F → 302 Google consent
  → /auth/google/callback?code=…&state=… → session cookie → /
```

- `/auth/google/start` builds the consent URL with
  `scope=openid email profile https://www.googleapis.com/auth/gmail.modify`,
  `access_type=offline` and `prompt=consent` (both required for a refresh token).
- `state` is an HMAC-signed, relative `next` path; tampering or external URLs
  fall back to `/`. Browser pages get a 302 to `/login`; `/api/*` and
  `/webhook/*` stay **401 JSON**.
- The session is a signed, HttpOnly cookie (`gleaner_session`, 24 h TTL) keyed
  with `SIGNING_SECRET`. Secure flag follows the `PUBLIC_BASE_URL` scheme.

Dashboard features: downloads table, ZIP download, `.eml` drag & drop upload,
Gmail filter settings, **Nu synchroniseren**, Apps Script token, logout.

## Gmail sync (POC: manual)

The dashboard lets the user pick:

- **Minimal age**: presets 30 days, 60 days, 5 weeks, 1 year, 2 years, or a
  custom number of days (default **30**).
- **Minimum attachment size** in MB (default **10**).

`POST /api/gmail/sync` (session required) then:

1. builds `has:attachment larger:{MB}M older_than:{days}d -label:bijlagen-verwerkt`;
2. fetches at most `SYNC_MAX_MESSAGES` (default 50) message ids;
3. parses the raw RFC822 message with the stdlib `email` package and keeps only
   attachments at least `{MB}` MB;
4. stores them with the existing encrypted `save_email()`;
5. inserts a rewritten message (body text + download link, `Message-ID` /
   `In-Reply-To` / `References` preserved so the thread survives) labelled
   `bijlagen-verwerkt`, and trashes the original;
6. emails the download link; mail failures never fail the sync.

Errors are isolated per message: the response is
`{processed, skipped, errors, query}`. A missing/revoked refresh token returns
**428** so the UI can ask the user to log in again.

### Google Cloud prerequisites

- The OAuth consent screen must allow `gmail.modify` (**restricted** scope).
- With publishing status **Testing**, only accounts on the **Test users**
  allowlist can grant it — being the project owner is **not** an exception once
  non-basic scopes are requested. Add your own Google account explicitly.
- Also in Testing, refresh tokens expire after **7 days**. Automatic background
  sync will need either publishing + verification or periodic re-consent.

### Storage of Google credentials

The refresh token is Fernet-encrypted with the per-tenant key and written to
`STORAGE_ROOT/google_tokens/{tenant_hash}.enc` — never in plaintext, never in
logs, never in a path derived from request input. Sync settings are encrypted
the same way in `STORAGE_ROOT/settings/{tenant_hash}.enc`.

## Security model

| Surface | Auth | Scope |
|---|---|---|
| `GET /`, `/login`, `/logout` | session cookie / public login page | that user's tenant |
| `POST /api/gmail/sync`, `GET|POST /api/settings` | session cookie | that user |
| `POST /api/user/token` | session cookie | rotate own API token |
| `GET /api/downloads*` | `Authorization: Bearer <user token>` | that user's tenant |
| `POST /webhook/gmail-attachments` | `Authorization: Bearer <user token>` | that user's tenant |
| `GET /download/{tenant}/{id}?sig=` | HMAC-SHA256 over `tenant:id` | one file |
| `/admin/users` | `Authorization: Bearer <ADMIN_TOKEN>` | global |

Files on disk are Fernet-encrypted:
`HKDF-SHA256(USER_MASTER_KEY, salt=USER_KEY_SALT, info=tenant_hash)`.
No plaintext attachments, refresh tokens or settings on the PVC.

### Apps Script token (legacy)

`/api/user/token` still generates a personal bearer token for the old webhook;
plaintext is shown once, only its SHA-256 hash is stored. It becomes redundant
once the Gmail sync replaces AttachmentCleaner entirely.

## Environment

| Var | Required | Purpose |
|---|---|---|
| `GOOGLE_CLIENT_ID` | yes | OAuth client ID (Google Cloud project) |
| `GOOGLE_CLIENT_SECRET` | yes | OAuth client secret (in k8s Secret) |
| `GOOGLE_REDIRECT_URI` | yes | Callback URL registered in Google Cloud |
| `USER_MASTER_KEY` | yes | root key for per-user derivation (hex or base64, ≥16 bytes) |
| `USER_KEY_SALT` | recommended | HKDF salt; changing it invalidates existing ciphertext |
| `SIGNING_SECRET` | yes | download URL HMAC, session cookie + state HMAC |
| `ADMIN_TOKEN` | yes | protects `/admin/users` |
| `STORAGE_ROOT` | yes | PVC mount, default `/data/gmail-attachments` |
| `PUBLIC_BASE_URL` | yes | prefix for emailed links; HTTPS → secure cookies |
| `SMTP_*` | yes | notification mail |
| `RETENTION_DAYS` | no | `0` = never delete |
| `SYNC_MAX_MESSAGES` | no | max messages per manual sync run, default `50` |

Never commit real secrets. Non-secret config lives in Helm `values.yaml`;
secrets live in the k8s Secret `gleaner-webhook-secrets`.

## Tests

```bash
pip install -r requirements.txt
pytest -q        # 62 tests
```

New tests cover the login screen and signed `next`, encrypted refresh-token and
settings stores, MIME parsing/rewriting, the Gmail REST client and sync
orchestration (all Gmail calls faked). The 29 pre-existing tests remain green.

## Deployment (k3s / Helm)

```bash
docker build -t gleaner-webhook:v11 .
docker save gleaner-webhook:v11 -o /tmp/gleaner-v11.tar
sudo k3s ctr -n k8s.io images import /tmp/gleaner-v11.tar

# Chart: 08-infra-k3s/helm-charts/charts/gleaner-webhook
# Do NOT use --reuse-values: it drops newly added env vars.
helm -n default upgrade gleaner-webhook /path/to/chart
kubectl -n default rollout status deployment/gleaner-webhook
```

## AttachmentCleaner (legacy Apps Script)

Its **time trigger must be paused/deleted** in the Apps Script editor while the
Python sync is being piloted; otherwise both may process the same mail. Its
source is kept as a behavioural reference only — nothing is directly reusable
across the GAS V8 and Python runtimes. Both use the same `bijlagen-verwerkt`
label, so a mail handled by one is skipped by the other.

## Rotating `USER_MASTER_KEY`

Rotation is **not** automatic: existing files (including refresh tokens and
settings) are encrypted with the old key. Stop the deployment, re-encrypt with
`scripts/rotate_key.py`, update the Secret, restart.
