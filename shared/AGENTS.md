# shared — AI provider waterfall (GAS)

**Part of the monorepo.** See [../AGENTS.md](../AGENTS.md).

## OVERVIEW

`shared/AIProviders.gs` is the **single source** for the AI waterfall used by both GAS projects. It is plain GAS V8 (no modules, no exports) — every function becomes global when the file is pushed into a project. `scripts/sync-ai-providers.js` copies it byte-for-byte into `LabelReminder/AIProviders.gs` and `FollowUpReminder/AIProviders.gs`; those copies are generated and must not be hand-edited.

Waterfall (`callAI`): **Gemini (multi-key) → FreeLLMAPI → OpenRouter → caller fallback** (each project renders a template when all providers fail).

| Function | Purpose |
|---|---|
| `getGeminiApiKeys()` | Parse comma-separated `GEMINI_API_KEY` from Script Properties |
| `getFreeLLMApiKey()` / `getOpenRouterApiKey()` | Read the other Script Properties |
| `callGemini(prompt, opts)` | Gemini `generateContent`; rotates `keys × models` |
| `rankGeminiModels_(models)` | Pure ranking of stable `gemini-*-flash` / `-flash-lite` models |
| `getGeminiModelCandidates(apiKey)` | Cached `models.list` discovery for one key |
| `resolveGeminiModels(apiKey)` | Pin → cached winner → discovered → static fallbacks |
| `clearGeminiModelCache()` | Manual reset of discovery/winner caches (after key rotation) |
| `callFreeLLM(prompt, opts)` | OpenAI-compatible FreeLLMAPI, `CONFIG.FREE_LLM_API_URL` + `FREE_LLM_MODEL` |
| `callOpenRouter(prompt, opts)` | OpenRouter chat completions, `CONFIG.OPENROUTER_MODEL` |
| `callAI(prompt, opts)` | Tries the three in order, logs `[WARN]`, throws `All AI providers failed` |

Expected `CONFIG` keys in each project's `Code.gs`: `GEMINI_MODEL`, `GEMINI_PREFER` (optional), `GEMINI_MODEL_CACHE_HOURS` (optional), `FREE_LLM_API_URL`, `FREE_LLM_MODEL`, `OPENROUTER_API_URL` (optional), `OPENROUTER_MODEL`.

## GEMINI MODEL SELECTION

- `CONFIG.GEMINI_MODEL` is `'auto'` in both projects: the newest stable Flash model the key can call is discovered via `GET /v1beta/models` and tried first. Set a concrete id (for example `gemini-3.5-flash`) to pin it and skip discovery.
- Ranking keeps only `gemini-<major>.<minor>-flash` / `-flash-lite` entries that support `generateContent`. Preview, TTS, image, embedding, pro and codename models are excluded. Highest version wins; `CONFIG.GEMINI_PREFER` (`'flash'` default, or `'flash-lite'`) breaks ties within a version.
- The discovered list is cached per API-key fingerprint in Script Properties for `GEMINI_MODEL_CACHE_HOURS` (default 24). The last model that answered is cached separately for 6 hours and tried first.
- If discovery fails or every discovered model is unavailable (`404`/`429`/`5xx`), the chain continues through `gemini-flash-latest`, `gemini-3.5-flash`, `gemini-3.5-flash-lite`.
- Auth failures (`401`/`403`, or an API-key `400`) skip to the next key; other failures advance to the next model. The winning model is logged; keys never are.
- The Gemini API has no “free” flag. Free-tier eligibility depends on the Google Cloud project; “auto” means “newest stable Flash this key can actually call”.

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
- Both projects use `GEMINI_MODEL: 'auto'`. Model ids rot quickly (`gemini-2.5-flash` now returns `404` for new users), so hardcoding one is the main cause of waterfall failures. Use `clearGeminiModelCache()` after rotating `GEMINI_API_KEY`.
- `X-Title` and `OPENROUTER_API_URL` are now shared defaults (`script.google`, `https://openrouter.ai/api/v1/chat/completions`) with per-project overrides via `CONFIG`.
