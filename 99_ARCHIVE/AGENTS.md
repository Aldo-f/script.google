# 99_ARCHIVE — frozen reference code

**Part of the monorepo.** See [../AGENTS.md](../AGENTS.md).

## OVERVIEW

Dead code kept only as behavioural reference. **Nothing here is deployed or maintained.** Active replacements:

| Archive | Replaced by | Status |
|---|---|---|
| `AttachmentCleaner/` | `Gleaner/` (Python Gmail sync) | Time trigger must stay **paused** |
| `gleaner-web-old/` | `Gleaner/` (FastAPI service) | Superseded prototype (SQLite `gleaner.db`) |

## CONTENTS

- `AttachmentCleaner/Code.gs`, `MediaToPhotos.gs`, `Rollback.gs`, `TestCore.gs`, `appsscript.json`, `README.md`, `RollbackPlan.md` — GAS implementation: Advanced Gmail API, Drive backup folder `Gmail Bijlagen Backup`, label `bijlagen-verwerkt`, dry-run via `DRY_RUN`. Entry points (`processAttachments`, `dryRun`, `previewAttachments`, `setupTrigger`) have no trailing `_`; helpers do.
- `gleaner-web-old/` — earlier single-tenant web prototype: `Dockerfile`, `requirements.txt`, `pytest.ini`, `gleaner.db`, README.

## RULES

- Do NOT import, deploy, or "fix" archived code to satisfy current work. Copy the behaviour into the active project instead.
- Do NOT re-enable the AttachmentCleaner time trigger while Gleaner's sync is used — both process the same `bijlagen-verwerkt` label and would race on the same mail.
- Do NOT add an `AGENTS.md` inside the subfolders; this file is the boundary.
- If something must be resurrected, move it out of `99_ARCHIVE/` first and give it a proper `.clasp.json`/tests.

## PITFALLS

- `npm run push:attachment` / `pull:attachment` were removed because `99_ARCHIVE/AttachmentCleaner` has **no `.clasp.json`**. Restore a config first if you ever need to push it.
- The root `.clasp.json` was removed (it listed `99_ARCHIVE/AttachmentCleaner/*` and other stale paths); only per-project `.clasp.json` files remain.
- `AttachmentCleaner/TestCore.gs` and the archived tests are not run by CI or by `scripts/validate.js` (`PROJECTS` only has the two active projects).
- The old prototype's `gleaner.db` may contain real data — treat any file in this tree as potentially sensitive and do not publish it.
