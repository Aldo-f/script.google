# Remaining tasks

Versioned mirror of two linked Beads workspaces:

| Workspace | Location | Epic | Scope |
|---|---|---|---|
| Root / repo-wide | `.beads/` (repo root) | `bd_06-apps-script-google-a1v` | GAS projects, shared AI providers, CI, repo docs |
| Gleaner | `Gleaner/.beads/` | `gleaner-coy` | FastAPI service, its tests, docs and ops |

The root workspace is linked to the nested one with `bd repo add Gleaner`; a
`bd repo sync` hydrates the Gleaner issues into the root view (prefix
`gleaner-`, `source_repo=Gleaner`). **Edit Gleaner tasks inside `Gleaner/`** —
that is the source of truth; the root copy is a read-through snapshot.

- **Source of truth for status:** `bd list --pretty` / `bd show <id>`.
- **This file** is the in-repo, clone-friendly copy so tasks travel with the code
  (`*.beads/` is stealth-ignored in this workspace).
- Keep both in sync: when a bead closes or a new task is added, update this file.

## Baseline at time of writing

- `cd Gleaner && venv/bin/python -m pytest -q --ignore=tests/e2e` → **81 passed**.
- `npm run validate` → **All checks passed**.
- `diff -q shared/AIProviders.gs {LabelReminder,FollowUpReminder}/AIProviders.gs` → identical.
- Beads had **0 issues** (now seeded in two workspaces); hooks installed.

So the items below are latent bugs / unfinished documented work, not a red build.

## How to use

```bash
# Repo-wide / GAS tasks
cd /mnt/HDD1/dev/06-apps-script-google
bd list --pretty            # includes hydrated Gleaner issues
bd ready                    # issues ready to work (deps satisfied)
bd show <id>                # details + acceptance

# Gleaner tasks (source of truth; auto-discovers Gleaner/.beads)
cd Gleaner
bd list --pretty
bd show gleaner-coy
```

Fresh clone / re-link after the stealth-ignored DBs are absent:

```bash
cd Gleaner && bd init -p gleaner --skip-agents --skip-hooks
cd .. && bd repo add Gleaner && bd repo sync
# Gleaner auto-export keeps Gleaner/.beads/issues.jsonl current:
cd Gleaner && bd config set export.auto true
```

Recording convention: one bead per task, parented to the workspace's epic
(`bd_06-apps-script-google-a1v` or `gleaner-coy`), labels in
`bug|tests|ci|docs|ops|gas|gleaner|feature`, acceptance criteria on the bead.

## Summary

| Task | Bead | Workspace | Type | Area | Prio |
|---|---|---|---|---|---|
| A0 Restore clasp auth + deploy GAS changes | `…-a1v.19` | root | bug | gas/ops | 1 |
| A1 Fix `TestCore.gs` `composeBody`/`rewriteProse` refs | `…-a1v.1` | root | bug | gas | 1 |
| A2 Fix/skip failing Gleaner e2e sync test | `gleaner-be0dda91` | Gleaner | bug | gleaner | 1 |
| A3 `validate.js` exact function-name match | `…-a1v.3` | root | bug | gas/ci | 2 |
| A4 `validate.js` misleading message | `…-a1v.4` | root | chore | gas/ci | 3 |
| B1 Enable GAS tests in CI (`clasp run`) | `…-a1v.5` | root | chore | gas/ci | 2 |
| B2 Playwright CI + committed `package.json` | `gleaner-de946db7` | Gleaner | chore | gleaner/ci | 2 |
| B3 Tests for `scripts/migrate_legacy.py` | `gleaner-7a0f0371` | Gleaner | task | gleaner | 3 |
| B4 Deepen GAS `TestCore` mocks | `…-a1v.8` | root | task | gas | 3 |
| C1 `FLOW.md` FollowUpReminder 6h drift | `…-a1v.9` | root | task | docs | 2 |
| C2 ~~False AIProviders divergence claims~~ ✅ done (59164ce) | `…-a1v.10` | root | task | docs | — |
| C3 `TEST_COVERAGE.md` counts/archived rows | `…-a1v.11` | root | task | docs | 2 |
| C4 Gleaner e2e status in docs | `gleaner-7ce6cd17` | Gleaner | task | docs | 2 |
| C5 Document Beads workflow in AGENTS.md | `…-a1v.13` | root | chore | docs | 3 |
| D1 Publish/verify OAuth app (`gmail.modify`) | `gleaner-9a05d5ff` | Gleaner | task | gleaner/ops | 2 |
| D2 Automatic background sync | `gleaner-42f548fe` | Gleaner | feature | gleaner | 2 |
| D3 Retire legacy webhook + user token | `gleaner-c4afb914` | Gleaner | feature | gleaner | 3 |
| D4 k8s CronJob for `cleanup_expired.py` | `gleaner-0c50ac74` | Gleaner | task | gleaner/ops | 3 |
| D5 Document `migrate_legacy.py` adoption | `gleaner-1ac9e8c7` | Gleaner | task | gleaner/docs | 3 |

Root bead IDs are `bd_06-apps-script-google-a1v.N` (prefix omitted above).

Dependencies: **A3** (`…-a1v.3`) blocked by **A1** (`.1`); **D2**
(`gleaner-42f548fe`) blocked by **D1** (`gleaner-9a05d5ff`); **D3**
(`gleaner-c4afb914`) blocked by **D2** (`gleaner-42f548fe`).
D4's implementation lives in the external `08-infra-k3s` repo (chart is not in this repo).

---

## A. Concrete bugs / broken tests

### A0 — Restore clasp auth and deploy the GAS changes
- **Where:** `~/.clasprc.json` (local), `.github/workflows/clasp-sync.yml` (`CLASP_CREDENTIALS`),
  `LabelReminder/.clasp.json`, `FollowUpReminder/.clasp.json`
- **Problem:** The Gemini auto-discovery change is on GitHub (`59164ce`) but not deployed. Local
  `npm run push:label` fails with "No credentials found." (no `~/.clasprc.json`); the last CI
  `clasp-sync` run authenticated, then failed at "Push LabelReminder project" with
  "Requested entity was not found." (Apps Script API 404). The FollowUpReminder step was skipped.
- **Acceptance:** both script ids still exist and are reachable by the CI account; refresh
  `CLASP_CREDENTIALS` or run `npm run login` + `npm run push:label` / `push:followup`; both
  projects contain the auto-discovery `AIProviders.gs`; no token values committed.

### A1 — Fix FollowUpReminder `TestCore` composeBody/rewriteProse references
- **Where:** `FollowUpReminder/TestCore.gs:327-345`, `FollowUpReminder/Code.gs:396,434`
- **Problem:** tests call `rewriteProse` / `composeBody`; code defines `rewriteProse_` / `composeBody_`
  (trailing underscore hides them from the editor menu). `runAllCoreTests` catches the
  `ReferenceError` and logs a `[CRASH]`, so the suite is silently broken.
- **Acceptance:** tests call the real `_`-suffixed functions (or explicit aliases are added);
  `runAllCoreTests` has no `[CRASH]`; assertions pass; `npm run validate` stays green.

### A2 — Fix or skip failing Gleaner e2e sync happy-path test
- **Where:** `Gleaner/tests/e2e/test_sync_flow.py`
- **Problem:** `test_sync_flow_happy_path` returns **428** because no refresh token is stored
  (`has_gmail_connection` false) and the `sync.gmail_sync` monkeypatch is ineffective.
  Current outcome is **1 passed, 1 failed** (docs say "2 errors").
- **Acceptance:** the test passes with a stored/mocked refresh token and a correctly patched
  sync entry point, or is explicitly skipped with a clear reason; no live Gmail/network.

### A3 — `validate.js` exact function-name match
- **Where:** `scripts/validate.js` (`checkFunctions`)
- **Problem:** `code.includes("function ${fn}")` matches `rewriteProse_` for required
  `rewriteProse`, masking A1.
- **Acceptance:** exact `function <name>(` matching (underscore aliases intentional); A1's
  mismatch is caught; validate green after A1.

### A4 — `validate.js` misleading "not in Code.gs" message
- **Where:** `scripts/validate.js:148`
- **Problem:** the per-file info line lists required functions missing **from that file**, but
  labels them "not in Code.gs"; for `AIProviders.gs`/tests it prints most of the list.
- **Acceptance:** message accurately describes per-file missing functions (or is removed).

## B. Missing test / CI coverage

### B1 — Enable GAS tests in CI via `clasp run`
- **Where:** `.github/workflows/validate.yml:90` (`if: false`)
- **Acceptance:** test project + `CLASP_CREDENTIALS`/`CLASP_TEST_PROJECT_ID`; step enabled;
  `runAllTests`, `runAllCoreTests` (optionally `runAllAITests`) run; failures fail CI; docs updated.

### B2 — Wire Playwright e2e into CI and commit `package.json`
- **Where:** `Gleaner/.gitignore:10` ignores `package.json`; no lockfile; specs not in CI.
- **Acceptance:** `Gleaner/package.json` + lockfile committed; CI installs Playwright chromium
  and runs `npx playwright test` with `E2E_PYTHON`; or specs gated/skipped with a documented reason.

### B3 — Tests for `scripts/migrate_legacy.py`
- **Acceptance:** pytest covers dry-run and real migration on `tmp_path`; tenant isolation + no
  plaintext payload on disk; CI green.

### B4 — Deepen GAS `TestCore` mocks
- **Where:** `TEST_COVERAGE.md` coverage gaps.
- **Acceptance:** happy path + one skip/error path per core workflow; meaningful assertions.

## C. Spec / doc drift

### C1 — `FLOW.md` FollowUpReminder 6h drift
- **Where:** `FLOW.md:18,19,172,173`
- **Fix:** FollowUpReminder = Tue 08:00 digest, Thu 09:00 escalation, daily 06:00 label sync.
  Leave LabelReminder (really every 6h) unchanged.

### C2 — Remove false AIProviders divergence claims — ✅ done in `59164ce`
- **Where:** `LabelReminder/AGENTS.md`, `FollowUpReminder/AGENTS.md` (PITFALLS)
- **Fix:** `shared/AIProviders.gs` is the single source; `npm run sync:ai` + validate enforce parity.

### C3 — `TEST_COVERAGE.md` suite counts + archived rows
- **Actual `^function test` counts:** FollowUpReminder `Test.gs` 17, `TestCore.gs` 12,
  `AIProviders.test.gs` 11 (updated in `59164ce`); LabelReminder `Test.gs` 14, `TestCore.gs` 11.
- Archivi: drop/mark the AttachmentCleaner TestCore row (archived, not run).

### C4 — Gleaner e2e status in docs
- **Where:** `Gleaner/tests/AGENTS.md`, `TEST_COVERAGE.md`
- **Fix:** state the real outcome (1 passed / 1 failed until A2 lands) and how to run it.

### C5 — Document the Beads workflow in `AGENTS.md`
- **Acceptance:** root `AGENTS.md` documents `bd list/create`, `BEADS_DIR`, hooks, and the rule
  that this file mirrors the epic.

## D. Product / ops follow-ups

### D1 — Publish and verify Google OAuth app for `gmail.modify`
- **Why:** Testing status + restricted scope ⇒ allow-listed users only and **7-day** refresh tokens.
- **Acceptance:** verified/published app or documented periodic re-consent; tokens survive >7 days;
  README/FLOW updated.

### D2 — Automatic background Gmail sync
- **Why:** README still says "POC: manual"; only dashboard-triggered `POST /api/gmail/sync` exists.
- **Acceptance:** scheduled per-user sync with per-message error isolation and cooldown; 428 surfaced
  where the user can see it; tests + docs.

### D3 — Retire legacy Apps Script webhook and user token
- **Where:** `POST /webhook/gmail-attachments`, `POST /api/user/token`.
- **Acceptance:** removed or hard-disabled behind a documented flag; dashboard token UI removed;
  tests updated; `99_ARCHIVE/` stays reference-only.

### D4 — Schedule `cleanup_expired.py` in k8s for all users
- **Why:** retention today is per-user at sync start + manual script; no all-user schedule.
- **Acceptance:** CronJob in external `08-infra-k3s` runs it on a schedule against `STORAGE_ROOT`;
  documented in `Gleaner/README.md`.

### D5 — Document `migrate_legacy.py` adoption
- **Acceptance:** README documents preconditions (stop writes), dry-run first, exact command,
  expected output.
