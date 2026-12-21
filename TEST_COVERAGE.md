# Test Coverage Summary

## Project: ~/dev/06-apps-script-google

### Test Files

| Project | Test File | Purpose | Suites |
|---------|-----------|---------|--------|
| **FollowUpReminder** | `Test.gs` | Core parsing/extraction/building functions | 19 |
| **FollowUpReminder** | `AIProviders.test.gs` | Gemini ranking/discovery mocks + live AI waterfall | 11 |
| **FollowUpReminder** | `TestCore.gs` | Core workflow functions (new) | 18 |
| **LabelReminder** | `Test.gs` | Core parsing/language/fallback functions | 14 |
| **LabelReminder** | `TestCore.gs` | Core workflow functions (new) | 16 |
| **AttachmentCleaner** | `TestCore.gs` | Core workflow / pure functions (new) | 11 |

### Master Test Runners

- `runAllTestsMaster()` - runs ALL tests for FollowUpReminder (3 test files)
- `runAllTestsMaster()` - runs ALL tests for LabelReminder (2 test files)

### Running Tests

```bash
# Local validation (syntax only)
npm run validate

# In Apps Script editor (actual execution):
# 1. clasp push
# 2. Run runAllTestsMaster() in each project
```

### CI Integration

The GitHub Actions workflow (`.github/workflows/validate.yml`) has a **disabled** step to run tests via `clasp run` against a test Apps Script project. Enable by:

1. Create a test Apps Script project
2. Add secrets: `CLASP_CREDENTIALS` and `CLASP_TEST_PROJECT_ID`
3. Change `if: false` to `if: true` in the workflow

### Coverage Gaps (Remaining)

| Function Category | Status | Notes |
|-------------------|--------|-------|
| Pure parsing/extraction | ✅ Well covered | Test.gs files |
| AI waterfall | ✅ Covered | AIProviders.test.gs |
| Gemini model ranking/discovery | ✅ Covered | Mocked `models.list` + `generateContent`; excludes preview/TTS/image, tests 503/404 fallback and winner caching |
| Core workflow (checkReminders, checkDigests, etc.) | 🔄 Stubs added | TestCore.gs - mocks need improvement |
| GmailApp integration | ❌ Not testable in CI | Requires real Gmail access |
| Trigger/setup functions | 🔄 Stubs added | TestCore.gs - function existence only |

### Test Commands

```bash
# Validate syntax locally
npm run validate

# Push to Apps Script (requires clasp login)
npm run push:label
npm run push:followup

# Run tests in Apps Script editor:
# - FollowUpReminder: runAllTestsMaster()
# - LabelReminder: runAllTestsMaster()
```

### Next Steps

1. **Enable CI test execution** - Add test project and secrets
2. **Improve mocks** - TestCore.gs functions need better GmailApp mocking for meaningful tests
3. **Add edge case tests** - More boundary conditions for pure functions
4. **Consider test project automation** - Script to provision test project via Apps Script API

---

## Gleaner webhook (`Gleaner/`, pytest)

Run with `cd Gleaner && venv/bin/python -m pytest -q --ignore=tests/e2e` — **81 tests passing**
(CI: `.github/workflows/gleaner.yml`).

| Test file | Purpose | Tests |
|-----------|---------|-------|
| `test_api.py` | Admin auth, webhook bearer auth, tenant isolation, signed downloads, `.eml` size cap | 8 |
| `test_auth.py` | Google start redirect, callback valid/invalid, state nonce + TTL, dashboard login gate, user display, logout, API gate, token rotation | 11 |
| `test_config.py` | Settings read from env | 1 |
| `test_crypto.py` | Tenant hash stability, encrypt/decrypt roundtrip, cross-user failures, missing key | 4 |
| `test_download_links.py` | Signed URL expiry, expired/bad signature, legacy no-exp links | 4 |
| `test_eml_rollback.py` | Original `.eml` backup retrieval | 3 |
| `test_gmail_forbidden.py` | 403 propagation from Gmail | 3 |
| `test_gmail_service.py` | Query builder, token refresh, `invalid_grant`, pagination, base64url raw, `threadId`, label reuse, insert, sync orchestration, idempotency | 12 |
| `test_google_tokens.py` | Refresh-token roundtrip, encryption at rest, cross-tenant failure, tampering, overwrite | 5 |
| `test_login_page.py` | Dutch login page, `next` propagation, Gmail scope/offline params, signed state, open-redirect/tamper rejection, page-vs-API auth | 8 |
| `test_mime.py` | RFC822 parsing, size floor, attachment stripping, thread headers, unicode subject | 5 |
| `test_rotate_key.py` | Offline key-rotation script dry-run and re-encryption | 2 |
| `test_settings.py` | Defaults, persistence, clamping, tenant isolation, encryption at rest | 5 |
| `test_storage.py` | Encrypted-at-rest, roundtrip, tenant isolation, metadata, idempotency, retention | 6 |
| `test_users.py` | Token hashing, token→user resolution, disk reload, duplicate rejection | 4 |

All Gmail/Google HTTP calls are faked (no network). `tests/conftest.py` reloads
all app modules per test with an isolated `STORAGE_ROOT`; import app modules
**inside** test functions so they see the reloaded globals.
Session cookies are forged with the test `SIGNING_SECRET` for authenticated routes.