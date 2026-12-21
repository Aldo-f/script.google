# AGENTS.md — Gmail automation monorepo (Apps Script + Gleaner)

**Repo:** `/mnt/HDD1/dev/06-apps-script-google` · **Branch:** main · **CI:** `.github/workflows/validate.yml` (GAS checks) + `clasp-sync.yml` (push on main) + `gleaner.yml` (Python tests)

## Repo map

| Path | What it is | Docs |
|---|---|---|
| `LabelReminder/` | GAS: label-based reminders, 6h trigger | [LabelReminder/AGENTS.md](LabelReminder/AGENTS.md) |
| `FollowUpReminder/` | GAS: AWV dossier follow-up, Tue/Thu triggers | [FollowUpReminder/AGENTS.md](FollowUpReminder/AGENTS.md) |
| `shared/` | Canonical `AIProviders.gs` waterfall, copied into each project | [shared/AGENTS.md](shared/AGENTS.md) |
| `Gleaner/` | FastAPI multi-tenant Gmail attachment service | [Gleaner/AGENTS.md](Gleaner/AGENTS.md) |
| `Gleaner/app/` | Python modules (crypto, storage, auth, sync, …) | [Gleaner/app/AGENTS.md](Gleaner/app/AGENTS.md) |
| `Gleaner/app/routers/` | HTTP routes + auth surfaces | [Gleaner/app/routers/AGENTS.md](Gleaner/app/routers/AGENTS.md) |
| `Gleaner/tests/` | pytest + Playwright e2e | [Gleaner/tests/AGENTS.md](Gleaner/tests/AGENTS.md) |
| `scripts/validate.js` | Local GAS validator (`npm run validate`) | [scripts/AGENTS.md](scripts/AGENTS.md) |
| `scripts/sync-ai-providers.js` | Copies `shared/AIProviders.gs` into both projects | [scripts/AGENTS.md](scripts/AGENTS.md) |
| `99_ARCHIVE/` | Frozen AttachmentCleaner + old prototype | [99_ARCHIVE/AGENTS.md](99_ARCHIVE/AGENTS.md) |
| `.github/workflows/` | CI (GAS validate/push + Gleaner pytest) | — |

Tooling state, not product code: `.beads/`, `.omo/`, `.hermes/`, `.codegraph/`, `graphify-out/`.

## Dev

- `npm run validate` — syntax + required functions + `CONFIG =` + shared/project `AIProviders.gs` parity (`scripts/validate.js`, only LabelReminder + FollowUpReminder)
- `npm run sync:ai` — copy `shared/AIProviders.gs` into both projects (also runs automatically before `push:label` / `push:followup`)
- `npm run push:label` / `push:followup` (`clasp push --force` from each project dir)
- `npm run pull:label` / `pull:followup`
- `npm run login` / `logout`; `npm run list`
- `clasp run functionName` / `clasp tail-logs --simplified`
- **GAS tests:** never run in CI (`if: false`); run manually in the editor via `runAllTests()` / `runAllAITests()` / `runAllCoreTests()` (see per-project docs)
- **Gleaner:** `cd Gleaner && venv/bin/python -m pytest -q --ignore=tests/e2e` (the populated venv is `venv/`; `.venv/` lacks deps); the same command runs in `.github/workflows/gleaner.yml`. See [Gleaner/tests/AGENTS.md](Gleaner/tests/AGENTS.md).

## Setup (Script Properties)

`GEMINI_API_KEY` (comma-separated, primary) · `FREE_LLM_API_KEY` (optional) · `OPENROUTER_API_KEY` (optional). Fallback template when all AI providers fail. `setup()` in each `Code.gs` logs missing keys.

Gemini models are auto-discovered (`CONFIG.GEMINI_MODEL: 'auto'`): newest stable `gemini-*-flash` first, with Flash-Lite and static fallbacks. Set a concrete id to pin; run `clearGeminiModelCache()` after rotating keys. See [shared/AGENTS.md](shared/AGENTS.md).

## GAS projects

- **LabelReminder** — `remind-every/{N}{unit}` (`week/weeks/day/month/year`, NL variants too); replied threads auto-pause to `remind-every/on-hold`; `CONFIG.CREATE_DRAFTS` is `true` by default. Trigger: every 6h.
- **FollowUpReminder** — labels `FollowUp/Active`, `FollowUp/Closed`, `FollowUp/Escalated`, `FollowUp/{N}`; dossier code from `KM-2026-XXXXX`; escalation after `ESCALATE_AFTER` reminders (default 3). Triggers: digest Tue 08:00, escalation Thu 09:00, label sync daily 06:00 — **not** every 6h.
- **AttachmentCleaner** — archived under `99_ARCHIVE/AttachmentCleaner`; its time trigger must stay **paused** while Gleaner's Python sync is piloted. Uses the same `bijlagen-verwerkt` label so the two do not double-process mail.
- All `.gs` files are deployed through each project's `.clasp.json` `filePushOrder`; keep the order when adding files.

## Gleaner (FastAPI)

Multi-tenant Gmail attachment service: Google login, encrypted per-tenant storage, manual Gmail sync that rewrites messages to a download link. Read [Gleaner/AGENTS.md](Gleaner/AGENTS.md) before touching it. Non-negotiables:

- Every storage operation goes through `Gleaner/app/storage.py` with a `user_id`; never build a path from request input.
- Attachment data, refresh tokens and sync settings are Fernet-encrypted (HKDF per tenant); `users.json` holds only user ids plus SHA-256 token hashes. Never write plaintext payloads into `STORAGE_ROOT`, never log tokens.
- `GmailAuthError` must surface as HTTP 428 (re-auth); `GmailForbidden` as 403.
- `Gleaner/app/main.py` is composition only; routes live in `Gleaner/app/routers/`.

## Conventions / anti-patterns

- Do NOT hard-code API keys or secrets — Script Properties (GAS) / environment (Gleaner) only. `creds.json` and `.clasprc.json` are local-only.
- Do NOT add `doGet`/`doPost` to the GAS projects — they are time-triggered.
- Do NOT edit `AIProviders.gs` in a project without also fixing the copy source — see Pitfalls.
- Do NOT revive code from `99_ARCHIVE/`; it is reference only.

## Pitfalls

- **`AIProviders.gs` has a single owner now:** edit `shared/AIProviders.gs`, then run `npm run sync:ai` (or any `push:*`, which runs it automatically). `npm run validate` fails if either project copy differs from `shared/`. Do not edit the project copies directly.
- **Root `.clasp.json` was removed.** It was stale (`FollowUpReminder/src/*` did not exist, `99_ARCHIVE/AttachmentCleaner/*` was included) and no npm script used it. Per-project `.clasp.json` files are the only effective config; CI no longer overwrites them.
- **`push:attachment` / `pull:attachment` were removed.** `99_ARCHIVE/AttachmentCleaner/` has no `.clasp.json`; the project is reference-only.
- **`validate.yml` does not check `rewriteWithLlm`** (an old doc claim). CI greps entry-point functions, `CONFIG =`, and runs `scripts/validate.js` (which checks `rewriteProse` and shared/project parity).
- `LabelReminder/TestIrritation.gs` (0 bytes) was removed from the project and `filePushOrder`; the other `TestIrritation*.gs` files remain.
- GAS test counts drift: `pytest`-style numbers in older docs are stale. Current Gleaner suite: **81 passed** with `--ignore=tests/e2e`; the 2 e2e tests still error without a running server/Gmail test user (see `Gleaner/tests/AGENTS.md`).
- FollowUpReminder docs that say "every 6h" are wrong; the actual triggers are weekly Tue/Thu + daily sync. Correct statement lives in `setup()`.
- `Gleaner/helm/` was removed; the chart is maintained in the external `08-infra-k3s` repo. Do not look for `values.yaml` here.
- Beads (`bd`) is initialized (`BEADS_DIR=/mnt/HDD1/dev/06-apps-script-google/.beads`, `git config beads.role maintainer`). `bd list --pretty --status open` for the kanban view.
