# FollowUpReminder — AWV Case Follow-Up

**Part of `script.google` monorepo.** See root [AGENTS.md](../AGENTS.md) for shared context (AI providers, clasp config, CI).

## OVERVIEW
Automated follow-up of AWV notification cases for the municipality of Merelbeke-Melle. Scans Gmail for unanswered dossiers, sends digest summaries, escalates stubborn cases.

## ENTRY POINTS
| Function | Trigger | Purpose |
|----------|---------|---------|
| `checkDigests()` | Weekly Tue 08:00 | Sync labels + send digests for pending dossiers |
| `checkEscalations()` | Weekly Thu 09:00 | Sync labels + escalate overdue dossiers |
| `syncLabels()` | Daily 06:00 | Sync reminder count labels (`FollowUp/1`…`FollowUp/N`) |
| `previewPending()` | Manual | Show threads grouped by status (PENDING/DUE/ESCALATE/REPLIED) |
| `dryRun()` | Manual | Creates drafts for all pending digests+escalations |
| `testEscalationDraft()` | Manual | Debug: creates escalation draft with 3 real dossiers (bypasses config) |
| `setup()` | One-time | Creates labels + installs 3 scheduled triggers |

## WHERE TO LOOK
| File | Role |
|------|------|
| `Code.gs` | Main logic (~971 lines): CONFIG, digests, escalations, PDF, email |
| `Test.gs` | 17 test suites, `runAllTests()` / `runAllTestsMaster()` |
| `TestCore.gs` | 12 workflow suites (mocked Gmail), `runAllCoreTests()` |
| `AIProviders.test.gs` | 11 integration tests, `runAllAITests()` — model ranking/discovery mocks + live AI waterfall |
| `appsscript.json` | Manifest: Gmail v1, V8, 6 OAuth scopes |

## CONVENTIONS
- **Label scheme**: `FollowUp/Active`, `FollowUp/Closed`, `FollowUp/Escalated`, `FollowUp/{N}` (reminder count).
- **Dossier identification**: Extracts ticket code from subject (`KM-2026-XXXXX`), body, or location.
- **Cross-thread reply detection**: `batchCheckCrossThreadReply()` matches ticket codes across threads.
- **Escalation**: After `ESCALATE_AFTER` reminders (default: 3), sends separate escalation email + applies `FollowUp/Escalated`.
- **PDF**: `buildCombinedPdf()` merges all pending case PDF attachments into one.
- **AI digest**: `rewriteProse()` uses Gemini to rewrite official text into citizen-friendly language.
- **Fallback**: If AI fails, `buildFallbackDigest()` generates a plain-text digest.
- **Triggers**: Weekly digest (Tue) + escalation (Thu) + daily label sync (all via `ScriptApp.newTrigger()` with `.timeBased().onWeekDay()`).
- **Tests**: Pure-function unit tests (`runAllTests`, `runAllCoreTests`) plus a manual AI integration suite (`runAllAITests`, hits the live providers). Run in the Apps Script editor; CI skips tests.

## ANTI-PATTERNS
- **Do NOT** hard-code API keys — use Script Properties (`GEMINI_API_KEY`, `FREE_LLM_API_KEY`).
- **Do NOT** modify `AIProviders.gs` here — the canonical source is `shared/AIProviders.gs`.
- **Do NOT** add `doGet()`/`doPost()` — time-triggered only.
- **Do NOT** rely on docs saying "every 6h" — actual trigger schedule is weekly (Tue/Thu). See `setup()`.
- **Do NOT** leave `testEscalationDraft()` drafts in Gmail — they bypass `DRY_RUN` and always create real drafts.

## PITFALLS
- **`AIProviders.gs` is generated**: edit `shared/AIProviders.gs`, then run `npm run sync:ai` (or any `push:*`). `npm run validate` fails if this copy differs.
- `CONFIG.GEMINI_MODEL` is `'auto'` (newest usable stable Flash, then Flash-Lite, then static fallbacks). Do not pin a model id unless debugging; old ids return `404` (`gemini-2.5-flash` already does).
- `AIProviders.test.gs` mixes mocked discovery/ranking tests with **real network calls** (`testCallFreeLLM`, `testCallGemini`, `testCallAIWaterfall`, `testGenerateReminderText`, `testRewriteProse`) and spends quota; never wire it into a scheduled trigger.

## KEY FILES
```
FollowUpReminder/
├── Code.gs              # All logic (~971 lines)
├── Test.gs              # Unit tests (17 suites)
├── TestCore.gs          # Workflow tests with mocked Gmail (12 suites)
├── AIProviders.test.gs  # Live AI integration tests (6 suites)
├── appsscript.json      # Manifest
├── .clasp.json          # Per-project clasp config (pushes local AIProviders.gs)
└── AIProviders.gs       # Deployed waterfall copy — diverges from shared/
```
