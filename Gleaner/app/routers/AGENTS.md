# Gleaner / app / routers — HTTP surface

**Part of the Gleaner FastAPI service.** See [Gleaner/AGENTS.md](../../AGENTS.md), [app module map](../AGENTS.md), and the [root AGENTS.md](../../../AGENTS.md).

Routers are included once, in `app/main.py`, in this order: `auth`, `dashboard`, `api`, `sync`, `core`. Each file owns its `APIRouter()`; do not import routers into each other.

## ROUTES & AUTH SURFACES

| Router | Route | Auth | Notes |
|---|---|---|---|
| `auth` | `GET /login` | public | Dutch login screen; `next` is sanitized |
| `auth` | `GET /auth/google/start` | public | 302 to Google with signed state |
| `auth` | `GET /auth/google/callback` | public + signed `state` | Exchanges code, stores refresh token, sets session cookie |
| `auth` | `GET /logout` | public | Deletes `gleaner_session`, redirects `/login` |
| `dashboard` | `GET /`, `GET /dashboard/` | session cookie | 302 `/login?next=%2F` when absent; renders `dashboard.html` |
| `api` | `GET /api/downloads`, `GET/DELETE /api/downloads/{id}` | bearer user token | JSON list/item/delete |
| `api` | `POST /api/upload-eml` | bearer user token | Multipart `.eml`; re-parses attachments |
| `api` | `POST /api/user/token` | session cookie | Rotates the user's Apps Script bearer token (plaintext once) |
| `api` | `GET/POST /api/settings` | session cookie | Sync age/size prefs, encrypted at rest |
| `sync` | `POST /api/gmail/sync` | session cookie | 428 no/expired token, 403 forbidden, 429 cooldown, 500 other |
| `core` | `POST/GET /admin/users` | `ADMIN_TOKEN` bearer | Add/list users; add returns plaintext token once |
| `core` | `POST /webhook/gmail-attachments` | bearer user token | Legacy Apps Script webhook |
| `core` | `GET /download/{tenant}/{id}?sig=&exp=` | HMAC signature | No session; rejects expired links; decrypts by tenant hash |
| `core` | `GET /api/eml/{id}` | bearer user token | Original `.eml` backup for rollback |
| `core` | `GET /health` | public | Status + storage path + counts |

## CONVENTIONS

- **Browser pages redirect, APIs return JSON.** `dashboard` catches `HTTPException` and 302s to `/login`; all `/api/*` and `/webhook/*` endpoints let the 401/403 propagate.
- **Three distinct credentials** — do not mix them: session cookie (`current_session_user`), personal bearer token (`Depends(require_user)`), and signed download URL (`verify_download`). Admin uses `Depends(require_admin)` with `ADMIN_TOKEN`.
- **Route ownership:** add session-gated UI/API to `dashboard`/`api`/`sync`; add token/HMAC/admin/webhook/health endpoints to `core`.
- The download route must verify `sig` **before** calling `read_zip_by_hash(tenant, …)`.
- New routes that touch storage must pass the authenticated `user_id` into `storage.py`; never accept a `user_id`/tenant from the request.
- Keep response shapes stable: dashboard JS (`templates/dashboard.html`) and e2e specs assert on `#syncBtn`, `#syncResult`, download URLs, and `{processed, skipped, errors, query}`.

## ANTI-PATTERNS

- Do NOT add a route that derives a path from `download_id` or `tenant` without `storage.py` + signature checks.
- Do NOT return the `ADMIN_TOKEN` or refresh token in any response; `/api/user/token` and `/admin/users` return the *personal* token once by design.
- Do NOT add `GET /api/...` routes guarded only by the session cookie if the dashboard calls them with `Authorization: Bearer` (and vice versa).
- Do NOT duplicate `include_router` calls or reorder them so `core`'s `/download/...` shadows another path.
- Do NOT trust `next`/`state` from the query string; only `read_state_full()` output with a matching `gleaner_oauth_nonce` cookie is safe.
- The callback rejects missing/mismatched/expired state with **400** (do not restore the old fall-back-to-`/` behaviour).

## PITFALLS

- `/` and `/dashboard/` are aliases on the same handler; both must stay in sync.
- `auth.py` calls `auth_module.exchange_google_code` (module attribute, not a direct import) so tests can monkeypatch it. Keep that indirection.
- `core.py` imports `read_zip_by_hash` rather than decrypting directly — keep the crypto boundary.
- The legacy webhook still sends mail synchronously; unlike `sync.py`, an SMTP exception here is **not** swallowed (see `core.receive_attachments`).
