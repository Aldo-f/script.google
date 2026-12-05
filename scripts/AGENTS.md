# scripts — local GAS validation

**Part of the monorepo.** See [../AGENTS.md](../AGENTS.md).

## OVERVIEW

- `scripts/validate.js` is the canonical local check behind `npm run validate`. It is Node ESM, reads files directly, and exits non-zero on the first failed project group.
- `scripts/sync-ai-providers.js` copies `shared/AIProviders.gs` into both project directories. It runs before `push:label`/`push:followup` (via `prepush:*`) and in both CI workflows.

## WHAT IT CHECKS

1. **`shared/*.gs`** — Node syntax parse + presence of `getGeminiApiKeys`, `getFreeLLMApiKey`, `callFreeLLM`, `callGemini`, `callAI`.
2. **`shared/` ↔ project parity** — `LabelReminder/AIProviders.gs` and `FollowUpReminder/AIProviders.gs` must be byte-identical to `shared/AIProviders.gs` (run `npm run sync:ai`).
3. **`LabelReminder` and `FollowUpReminder`** (`PROJECTS` constant, in that order):
   - syntax of every `.gs` via `new Function(...)` with stubbed globals (`GmailApp`, `ScriptApp`, `UrlFetchApp`, `DriveApp`, `DocumentApp`, `HtmlService`, `Utilities`, `Logger`, `PropertiesService`, …);
   - required entry-point functions per project (`REQUIRED_FUNCTIONS`);
   - presence of `CONFIG =` in each project's code.
3. Prints `✅`/`❌` per file and a final summary; exit code `1` if anything failed.

## RUN

```bash
npm run validate        # from repo root
npm run sync:ai         # refresh project copies from shared/
node scripts/validate.js
```

## CONVENTIONS

- New `.gs` entry points must be added to both `REQUIRED_FUNCTIONS` (here) and `.github/workflows/validate.yml` if CI should enforce them.
- Syntax stubs are intentionally minimal; if a new `.gs` touches a new Apps Script service, add a stub or the parse will fail on a ReferenceError.
- This script checks **syntax + names**, not behaviour. Real tests run inside the Apps Script editor (`runAllTests`, `runAllCoreTests`, `runAllAITests`, `runAllTestsMaster`).

## ANTI-PATTERNS

- Do NOT use this script as a substitute for the Apps Script test runners or `clasp run`.
- Do NOT add secret values or network calls.
- Do NOT rely on CI covering the same set: `.github/workflows/validate.yml` runs `sync-ai-providers.js` and `scripts/validate.js` plus a syntax sweep and entry-point greps; keep both in sync when adding an entry point.

## PITFALLS

- `validate.js` and `validate.yml` already drift: CI checks fewer functions, and neither checks `rewriteProse`/`rewriteWithLlm` consistently (the old "CI checks `rewriteWithLlm`" claim is false).
- `find . -name "*.gs"` in CI would include archived code; the local script avoids this by hardcoding `PROJECTS`.
- `push:attachment`/`pull:attachment` were removed because `99_ARCHIVE/AttachmentCleaner/` has no `.clasp.json`.
