# shared — AI provider waterfall (GAS)

**Part of the monorepo.** See [../AGENTS.md](../AGENTS.md).

## OVERVIEW

`shared/AIProviders.gs` is the **single source** for the AI waterfall used by both GAS projects. It is plain GAS V8 (no modules, no exports) — every function becomes global when the file is pushed into a project. `scripts/sync-ai-providers.js` copies it byte-for-byte into `LabelReminder/AIProviders.gs` and `FollowUpReminder/AIProviders.gs`; those copies are generated and must not be hand-edited.

Waterfall (`callAI`): **Gemini (multi-key) → FreeLLMAPI → OpenRouter → caller fallback** (each project renders a template when all providers fail).

| Function | Purpose |
|---|---|
| `getGeminiApiKeys()` | Parse comma-separated `GEMINI_API_KEY` from Script Properties |
| `getFreeLLMApiKey()` / `getOpenRouterApiKey()` | Read the other Script Properties |
| `callGemini(prompt, opts)` | Gemini `generateContent`; rotates through keys, `CONFIG.GEMINI_MODEL` |
| `callFreeLLM(prompt, opts)` | OpenAI-compatible FreeLLMAPI, `CONFIG.FREE_LLM_API_URL` + `FREE_LLM_MODEL` |
| `callOpenRouter(prompt, opts)` | OpenRouter chat completions, `CONFIG.OPENROUTER_MODEL` |
| `callAI(prompt, opts)` | Tries the three in order, logs `[WARN]`, throws `All AI providers failed` |

Expected `CONFIG` keys in each project's `Code.gs`: `GEMINI_MODEL`, `FREE_LLM_API_URL`, `FREE_LLM_MODEL`, `OPENROUTER_API_URL` (optional), `OPENROUTER_MODEL`.

## CONVENTIONS

- Keys come from **Script Properties only**: `GEMINI_API_KEY`, `FREE_LLM_API_KEY`, `OPENROUTER_API_KEY`. Never hard-code them.
- `opts` is only `{ maxTokens?: number }`; default `maxTokens` is 800.
- Throwing on a failed provider is intentional — `callAI` catches and falls through; callers catch the final throw and use their template fallback.
- Keep the file dependency-free (no `Logger`-only helpers that a project might not deploy, no `doGet`/`doPost`).
- Deploy order is defined by each project's `.clasp.json` `filePushOrder` (`AIProviders.gs` first).
## ANTI-PATTERNS

- Do NOT add project-specific logic (labels, dossier parsing, email bodies) here.
- Do NOT change the waterfall order without updating both projects' tests (`FollowUpReminder/AIProviders.test.gs`, `runAllAITests()`).
- Do NOT rely on per-project copies staying in sync — see below.

## PITFALLS — edit `shared/`, never the copies

- `npm run push:label` / `push:followup` run `prepush:*` → `scripts/sync-ai-providers.js` first, so the project copies are refreshed before clasp pushes them. Running `clasp push` by hand skips that step.
- `npm run validate` compares each project `AIProviders.gs` with `shared/` and fails on any difference. If it fails, run `npm run sync:ai`.
- CI (`validate.yml` and `clasp-sync.yml`) runs `sync-ai-providers.js` before validating/pushing.
- `LabelReminder/Code.gs` uses `gemini-2.5-flash`; `FollowUpReminder/Code.gs` uses `gemini-3.5-flash`, and the shared fallback is `gemini-2.0-flash`. Verify the model id is valid for the Gemini API before blaming the waterfall for failures.
- `X-Title` and `OPENROUTER_API_URL` are now shared defaults (`script.google`, `https://openrouter.ai/api/v1/chat/completions`) with per-project overrides via `CONFIG`.
