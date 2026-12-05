# LabelReminder — Universal Label Reminders

**Part of `script.google` monorepo.** See root [AGENTS.md](../AGENTS.md) for shared context (AI providers, clasp config, CI).

## OVERVIEW
Scans Gmail for threads with `remind-every/*` labels, sends AI‑generated reminder replies after the interval elapses. Works on any inbox — not tied to a specific recipient.

## ENTRY POINTS
| Function | Trigger | Purpose |
|----------|---------|---------|
| `checkReminders()` | Every 6h | Core loop: auto-pause replied threads → send AI reminders |
| `previewReminders()` | Manual | Log thread status (on-hold, due now, remaining days) |
| `dryRun()` | Manual | Creates Gmail drafts instead of sending |
| `setup()` | One-time | Creates labels + installs 6h trigger |
| `pauseRepliedThreads()` / `resumeAll()` | Manual | Bulk pause/resume all threads |

## WHERE TO LOOK
| File | Role |
|------|------|
| `Code.gs` | Main logic (~810 lines): CONFIG, all functions |
| `Test.gs` | 14 test suites, `runAllTests()` / `runAllTestsMaster()` |
| `TestCore.gs` | 11 workflow suites (mocked Gmail), `runAllCoreTests()` |
| `TestIrritation*.gs` | Ad-hoc/manual tests (see pitfalls) |
| `appsscript.json` | Manifest: Gmail v1, V8, 6 OAuth scopes |

## CONVENTIONS
- **Label pattern**: `remind-every/{N}{unit}` — supports `week`, `weeks`, `day`, `month`, `year` (and NL: `week`, `weken`, `dag`, `maand`, `jaar`).
- **Auto-pause**: Threads where recipient replied get `remind-every/on-hold` applied automatically.
- **AI language**: Detects original email language (NL/EN) and generates response in same language.
- **Recipient detection**: Scans all headers for non-self addresses (excludes ignored senders).
- **Config**: `CONFIG.CREATE_DRAFTS: true` by default — creates drafts, not sent emails.
- **Tests**: Pure-function unit tests via custom `assert(label, cond)`; runners live in the test files (`runAllTests`, `runAllTestsMaster`, `runAllCoreTests`). Run manually in the Apps Script editor — CI skips tests.

## ANTI-PATTERNS
- **Do NOT** hard-code API keys — use Script Properties (`GEMINI_API_KEY`, `FREE_LLM_API_KEY`).
- **Do NOT** modify `AIProviders.gs` here — the canonical source is `shared/AIProviders.gs`.
- **Do NOT** add `doGet()`/`doPost()` — this is a time-triggered script, not a web app.

## KEY FILES
```
LabelReminder/
├── Code.gs              # All logic (~810 lines)
├── Test.gs              # Unit tests (14 suites)
├── TestCore.gs          # Workflow tests with mocked Gmail (11 suites)
├── TestIrritation*.gs   # Ad-hoc tests (Combined/Count)
├── appsscript.json      # Manifest
├── .clasp.json          # Per-project clasp config (pushed copy; lists AIProviders.gs)
└── AIProviders.gs       # Deployed copy of the waterfall — diverges from shared/
```

## PITFALLS
- **`AIProviders.gs` is the deployed copy**, not `shared/AIProviders.gs`: `.clasp.json` `filePushOrder` lists the local file, and `npm run push:label` runs inside this directory. It already adds `OPENROUTER_API_URL` and a `gemini-2.0-flash` default that `shared/` lacks. Decide ownership before editing either copy.
- The empty `TestIrritation.gs` was removed from the project and `filePushOrder`; `TestIrritationCombined.gs` / `TestIrritationCount.gs` remain.
- `GEMINI_MODEL` here is `gemini-2.5-flash` (FollowUpReminder uses a different id); verify against the Gemini API before debugging the waterfall.
