# Gleaner / tests — pytest + Playwright

**Part of the Gleaner FastAPI service.** See [Gleaner/AGENTS.md](../AGENTS.md) and the [root AGENTS.md](../../AGENTS.md).

## OVERVIEW

- `pytest.ini`: `testpaths = tests`, `pythonpath = .` → run `pytest` from `Gleaner/`.
- Python suite: **81 passing** tests across 15 files; `tests/e2e/test_sync_flow.py` adds **2 live-server tests** that error without a running app/test user.
- CI: `.github/workflows/gleaner.yml` runs `pytest -q --ignore=tests/e2e` on Python 3.12.
- Playwright suite: 8 TypeScript specs (`.e2e.ts`) + a Gherkin feature describing the intended flow.

## RUN

```bash
cd Gleaner
venv/bin/python -m pytest -q    # populated venv; `.venv/` exists but has no deps

venv/bin/python -m pytest -q --ignore=tests/e2e   # unit/API only
venv/bin/python -m pytest -q tests/test_mime.py -k rewrite

# Playwright (deps are not vendored; package.json is gitignored)
cd tests/e2e
npm i -D @playwright/test && npx playwright install chromium
npx playwright test                # starts uvicorn via playwright.config.ts webServer
```

## TEST INVENTORY

| File | Tests | Covers |
|---|---|---|
| `test_api.py` | 8 | downloads API, `.eml` upload (+size cap), token rotation, settings endpoints |
| `test_auth.py` | 11 | Google start/callback, state nonce/TTL, session cookie, logout, dashboard |
| `test_config.py` | 1 | `settings.validate()` / required env |
| `test_crypto.py` | 4 | tenant hash, HKDF/Fernet roundtrip, cross-tenant failure |
| `test_download_links.py` | 4 | signed URL expiry, expired/bad signature, legacy links |
| `test_eml_rollback.py` | 3 | stored original `.eml` retrieval |
| `test_gmail_forbidden.py` | 3 | 403 → `GmailForbidden` → HTTP 403 |
| `test_gmail_service.py` | 12 | query builder, token refresh, Gmail REST calls (faked), `threadId`, sync idempotency |
| `test_google_tokens.py` | 5 | encrypted refresh-token store |
| `test_login_page.py` | 8 | login screen, `next` sanitization, redirects, tampered state |
| `test_mime.py` | 5 | parse + rewrite, header/threading preservation |
| `test_rotate_key.py` | 2 | offline `scripts/rotate_key.py` dry-run + re-encryption |
| `test_settings.py` | 5 | clamping, defaults, encrypted settings store |
| `test_storage.py` | 6 | save/list/read/delete, encryption at rest, idempotency, retention |
| `test_users.py` | 4 | user registry, token hashing/rotation |
| `e2e/test_sync_flow.py` | 2 | live-server sync flow (opt-in) |

## THE `conftest` FIXTURE (important)

`app_env` sets every required env var via `monkeypatch`, then **reloads** modules in `MODULES` order:

```
app.config, app.crypto, app.users, app.storage, app.emailer, app.auth,
app.google_tokens, app.settings_store, app.mime, app.gmail_service, app.deps,
app.sync, app.routers.*, app.main
```

Reason: `settings.STORAGE_ROOT` is bound at import time. Any test touching storage must use the `client`/`app_env` fixtures; new modules that capture settings at import must be added to `MODULES` (in dependency order). `client` returns a `TestClient` bound to the reloaded app.

## CONVENTIONS

- No real network: fake Gmail with `monkeypatch`/`httpx` transports, and monkeypatch `app.routers.auth.auth_module.exchange_google_code` for OAuth.
- Assert on status codes and JSON shapes (`{processed, skipped, errors, query}`), not on Dutch message strings except where the UI contract requires them.
- Keep tenant isolation explicit: test that user B cannot read user A's download/meta.
- For encrypted stores, assert ciphertext on disk (no plaintext substring) in addition to roundtrip behaviour.
- E2E uses a hand-built signed `gleaner_session` cookie (`user_id|exp|HMAC` with the same `SIGNING_SECRET` as `webServer.env`); when the cookie format changes, update `sync.e2e.ts`/`gleaner.e2e.ts`.

## ANTI-PATTERNS

- Do NOT import `app.main` before setting env; validation fails or binds the wrong storage root.
- Do NOT hardcode `usful.web@gmail.com`, tokens, or absolute paths in unit tests — use fixtures/`tmp_path`.
- Do NOT make `pytest` depend on Google credentials; keep live tests under `tests/e2e/` and fake everything else.
- Do NOT `rm -rf` a real `STORAGE_ROOT` in a test; always use `tmp_path`.

## PITFALLS

- Plain `pytest -q` exits non-zero because of the 2 e2e errors; CI runs the `--ignore=tests/e2e` form.
- `playwright.config.ts` resolves `APP_ROOT` from its own location and uses `${E2E_PYTHON:-python}`; set `E2E_PYTHON=venv/bin/python` to use the project venv.
- Playwright's `webServer.env` must keep `SIGNING_SECRET=test-signing-secret`, or the pre-signed cookies fail.
- OAuth callback tests must send a `gleaner_oauth_nonce` cookie matching the state nonce; a bare `sign_state(...)` now produces a 400.
- `test-storage/`, `test-results/`, and `cookies.txt` are gitignored; do not commit artifacts.
