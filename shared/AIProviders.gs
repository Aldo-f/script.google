/**
 * AIProviders.gs — Shared AI provider module
 *
 * Waterfall: Gemini (multi-key) → FreeLLMAPI → OpenRouter → fallback template
 *
 * Deployed to both LabelReminder and FollowUpReminder projects.
 * Relies on each project's CONFIG for {FREE_LLM_API_URL, FREE_LLM_MODEL, GEMINI_MODEL,
 * GEMINI_PREFER, GEMINI_MODEL_CACHE_HOURS, OPENROUTER_API_URL, OPENROUTER_MODEL}.
 * API keys are read from Script Properties (not CONFIG).
 *
 * GEMINI_MODEL: 'auto' (or unset) discovers the newest stable gemini-*-flash model
 * this key can call, then falls back through older Flash / Flash-Lite models.
 * Set a concrete model id to pin it and bypass discovery.
 *
 * Required Script Properties:
 *   GEMINI_API_KEY    — comma-separated Gemini API keys (optional)
 *   FREE_LLM_API_KEY  — comma-separated FreeLLMAPI keys (optional — fallback)
 *   OPENROUTER_API_KEY — comma-separated OpenRouter API keys (optional — fallback)
 */

// ════════════════════════════════════════════════════════════════════════════
// LOGGING
// ════════════════════════════════════════════════════════════════════════════

/**
 * Log through the host project's log() when it exists. The shared module is
 * deployed next to files that may not define one, and a missing logger must
 * never break the provider waterfall.
 * @param {string} msg
 */
function aiLog_(msg) {
  try {
    if (typeof log === 'function') log(msg);
  } catch (err) {
    // Ignore logging failures.
  }
}

// ════════════════════════════════════════════════════════════════════════════
// KEY RESOLUTION
// ════════════════════════════════════════════════════════════════════════════

/**
 * Parse a comma-separated Script Property into a list of keys.
 * "key1,key2,key3" → ["key1", "key2", "key3"]
 */
function parseApiKeys_(raw) {
  if (!raw) return [];
  return raw.split(',').map(k => k.trim()).filter(k => k.length > 0);
}

/** Comma-separated GEMINI_API_KEY keys from Script Properties. */
function getGeminiApiKeys() {
  return parseApiKeys_(PropertiesService.getScriptProperties().getProperty('GEMINI_API_KEY'));
}

/** Comma-separated FREE_LLM_API_KEY keys from Script Properties. */
function getFreeLLMApiKeys() {
  return parseApiKeys_(PropertiesService.getScriptProperties().getProperty('FREE_LLM_API_KEY'));
}

/** First FREE_LLM_API_KEY key, or null if not set. */
function getFreeLLMApiKey() {
  const keys = getFreeLLMApiKeys();
  return keys.length ? keys[0] : null;
}

/** Comma-separated OPENROUTER_API_KEY keys from Script Properties. */
function getOpenRouterApiKeys() {
  return parseApiKeys_(PropertiesService.getScriptProperties().getProperty('OPENROUTER_API_KEY'));
}

/** First OPENROUTER_API_KEY key, or null if not set. */
function getOpenRouterApiKey() {
  const keys = getOpenRouterApiKeys();
  return keys.length ? keys[0] : null;
}

// ════════════════════════════════════════════════════════════════════════════
// GEMINI (model discovery + multi-key / multi-model fallback)
// ════════════════════════════════════════════════════════════════════════════

const GEMINI_MODELS_ENDPOINT = 'https://generativelanguage.googleapis.com/v1beta/models';
const GEMINI_MODEL_LIST_CACHE_PREFIX = 'GEMINI_MODELS_CACHE_';
const GEMINI_MODEL_WINNER_CACHE_PREFIX = 'GEMINI_MODEL_WINNER_';
const GEMINI_MODEL_CACHE_HOURS_DEFAULT = 24;
const GEMINI_MODEL_WINNER_HOURS = 6;
// Safety nets used when discovery is unavailable or every discovered model fails.
// The aliases are resolved by Google to the current stable Flash/Flash-Lite model.
const GEMINI_FALLBACK_MODELS = [
  'gemini-flash-latest',
  'gemini-3.5-flash',
  'gemini-3.5-flash-lite',
];

/**
 * Stable, non-secret fingerprint of an API key for cache property names.
 * @param {string} apiKey
 * @returns {string}
 */
function geminiKeyFingerprint_(apiKey) {
  try {
    const digest = Utilities.computeDigest(
      Utilities.DigestAlgorithm.SHA_256,
      apiKey,
      Utilities.Charset.UTF_8
    );
    return digest
      .map(b => ((b < 0 ? b + 256 : b) + 0x100).toString(16).slice(1))
      .join('')
      .slice(0, 24);
  } catch (err) {
    // Fallback for environments without Utilities (e.g. a lightweight test harness).
    let hash = 5381;
    for (let i = 0; i < apiKey.length; i++) {
      hash = ((hash * 33) ^ apiKey.charCodeAt(i)) >>> 0;
    }
    return hash.toString(16);
  }
}

/**
 * How long a discovered model list stays valid.
 * @returns {number} hours
 */
function getGeminiModelCacheHours_() {
  const raw = CONFIG && CONFIG.GEMINI_MODEL_CACHE_HOURS;
  const hours = Number(raw);
  return isFinite(hours) && hours > 0 ? hours : GEMINI_MODEL_CACHE_HOURS_DEFAULT;
}

/**
 * Whether CONFIG pins a concrete model instead of using discovery.
 * @returns {string|null} pinned model id, or null for auto
 */
function getPinnedGeminiModel_() {
  const raw = CONFIG && CONFIG.GEMINI_MODEL;
  const value = raw == null ? '' : String(raw).trim();
  if (!value || value.toLowerCase() === 'auto') return null;
  return value.replace(/^models\//, '');
}

/**
 * Read the cached discovered model list for a key, if still fresh.
 * @param {string} apiKey
 * @returns {string[]|null}
 */
function readGeminiModelListCache_(apiKey) {
  try {
    const props = PropertiesService.getScriptProperties();
    const raw = props.getProperty(
      GEMINI_MODEL_LIST_CACHE_PREFIX + geminiKeyFingerprint_(apiKey)
    );
    if (!raw) return null;
    const entry = JSON.parse(raw);
    if (!entry || !Array.isArray(entry.models) || entry.models.length === 0) return null;
    const ttlHours = Number(entry.ttlHours) > 0 ? Number(entry.ttlHours) : getGeminiModelCacheHours_();
    const ageHours = (Date.now() - Number(entry.ts || 0)) / 3600000;
    if (!isFinite(ageHours) || ageHours > ttlHours) return null;
    return entry.models;
  } catch (err) {
    return null;
  }
}

/**
 * Cache the discovered model list for a key.
 * @param {string} apiKey
 * @param {string[]} models
 * @param {number} [ttlHours] overrides GEMINI_MODEL_CACHE_HOURS (used for short-lived fallbacks)
 */
function writeGeminiModelListCache_(apiKey, models, ttlHours) {
  try {
    PropertiesService.getScriptProperties().setProperty(
      GEMINI_MODEL_LIST_CACHE_PREFIX + geminiKeyFingerprint_(apiKey),
      JSON.stringify({
        ts: Date.now(),
        models: models,
        ttlHours: Number(ttlHours) > 0 ? Number(ttlHours) : getGeminiModelCacheHours_(),
      })
    );
  } catch (err) {
    aiLog_('[WARN] Could not cache Gemini model list: ' + err.message);
  }
}

/**
 * Read the last model that successfully answered for a key.
 * @param {string} apiKey
 * @returns {string|null}
 */
function getCachedGeminiWinner_(apiKey) {
  try {
    const props = PropertiesService.getScriptProperties();
    const raw = props.getProperty(
      GEMINI_MODEL_WINNER_CACHE_PREFIX + geminiKeyFingerprint_(apiKey)
    );
    if (!raw) return null;
    const entry = JSON.parse(raw);
    if (!entry || !entry.model) return null;
    const ageHours = (Date.now() - Number(entry.ts || 0)) / 3600000;
    if (!isFinite(ageHours) || ageHours > GEMINI_MODEL_WINNER_HOURS) return null;
    return String(entry.model);
  } catch (err) {
    return null;
  }
}

/**
 * Remember the model that answered successfully so it is tried first next time.
 * @param {string} apiKey
 * @param {string} model
 */
function rememberGeminiWinner_(apiKey, model) {
  try {
    PropertiesService.getScriptProperties().setProperty(
      GEMINI_MODEL_WINNER_CACHE_PREFIX + geminiKeyFingerprint_(apiKey),
      JSON.stringify({ ts: Date.now(), model: model })
    );
  } catch (err) {
    aiLog_('[WARN] Could not cache Gemini winning model: ' + err.message);
  }
}

/**
 * Drop a cached winner that stopped working.
 * @param {string} apiKey
 */
function forgetGeminiWinner_(apiKey) {
  try {
    PropertiesService.getScriptProperties().deleteProperty(
      GEMINI_MODEL_WINNER_CACHE_PREFIX + geminiKeyFingerprint_(apiKey)
    );
  } catch (err) {
    // Best effort only.
  }
}

/**
 * Clear all model discovery/winner caches. Useful after changing API keys.
 */
function clearGeminiModelCache() {
  const props = PropertiesService.getScriptProperties();
  const keys = typeof props.getKeys === 'function' ? props.getKeys() : [];
  keys
    .filter(
      k =>
        k.indexOf(GEMINI_MODEL_LIST_CACHE_PREFIX) === 0 ||
        k.indexOf(GEMINI_MODEL_WINNER_CACHE_PREFIX) === 0
    )
    .forEach(k => props.deleteProperty(k));
}

/**
 * Rank Gemini models newest-first. Only stable `gemini-<major>.<minor>-flash`
 * and `...-flash-lite` ids that support generateContent are eligible; preview,
 * TTS, image, embedding and other variants are excluded.
 *
 * Order: highest version first; within the same version the tier chosen by
 * CONFIG.GEMINI_PREFER ('flash' by default) wins, then the other tier.
 *
 * @param {Object[]} models Raw entries from models.list
 * @returns {string[]} Model ids without the `models/` prefix
 */
function rankGeminiModels_(models) {
  const preferLite =
    String((CONFIG && CONFIG.GEMINI_PREFER) || 'flash').toLowerCase() === 'flash-lite';
  const candidates = [];

  (models || []).forEach(model => {
    const name = String(model.name || '').replace(/^models\//, '');
    const methods = model.supportedGenerationMethods || [];
    if (methods.indexOf('generateContent') === -1) return;

    const match = name.match(/^gemini-(\d+)(?:\.(\d+))?-flash(-lite)?$/);
    if (!match) return;

    const major = parseInt(match[1], 10);
    const minor = parseInt(match[2] || '0', 10);
    const isLite = !!match[3];
    candidates.push({
      name: name,
      major: major,
      minor: minor,
      // 1 = matches the preferred tier, 0 = the other tier.
      tier: isLite === preferLite ? 1 : 0,
    });
  });

  candidates.sort((a, b) => {
    if (b.major !== a.major) return b.major - a.major;
    if (b.minor !== a.minor) return b.minor - a.minor;
    if (b.tier !== a.tier) return b.tier - a.tier;
    return a.name.localeCompare(b.name);
  });

  const seen = {};
  const ranked = [];
  candidates.forEach(c => {
    if (seen[c.name]) return;
    seen[c.name] = true;
    ranked.push(c.name);
  });
  return ranked;
}

/**
 * Fetch and rank models.list for one key. Returns [] on any failure so the
 * caller can fall back to the static list.
 * @param {string} apiKey
 * @returns {string[]}
 */
function fetchGeminiModels_(apiKey) {
  const collected = [];
  let pageToken = '';
  try {
    for (let page = 0; page < 5; page++) {
      let url =
        GEMINI_MODELS_ENDPOINT +
        '?key=' +
        encodeURIComponent(apiKey) +
        '&pageSize=200';
      if (pageToken) url += '&pageToken=' + encodeURIComponent(pageToken);

      const response = UrlFetchApp.fetch(url, {
        method: 'get',
        muteHttpExceptions: true,
      });
      const code = response.getResponseCode();
      if (code !== 200) {
        aiLog_('[WARN] Gemini model discovery HTTP ' + code + ', using fallbacks');
        break;
      }

      const parsed = JSON.parse(response.getContentText());
      (parsed.models || []).forEach(m => collected.push(m));
      pageToken = parsed.nextPageToken || '';
      if (!pageToken) break;
    }
  } catch (err) {
    aiLog_('[WARN] Gemini model discovery failed (' + err.message + '), using fallbacks');
  }
  return rankGeminiModels_(collected);
}

/**
 * Discovered models for a key, cached for GEMINI_MODEL_CACHE_HOURS. A failed
 * discovery caches the static fallbacks for one hour so a bad network moment
 * does not trigger a models.list request for every reminder in the same run.
 * @param {string} [apiKey] defaults to the first configured key
 * @returns {string[]}
 */
function getGeminiModelCandidates(apiKey) {
  if (!apiKey) {
    const keys = getGeminiApiKeys();
    if (keys.length === 0) return [];
    apiKey = keys[0];
  }

  const cached = readGeminiModelListCache_(apiKey);
  if (cached) return cached;

  const discovered = fetchGeminiModels_(apiKey);
  if (discovered.length > 0) {
    writeGeminiModelListCache_(apiKey, discovered);
  } else {
    writeGeminiModelListCache_(apiKey, GEMINI_FALLBACK_MODELS.slice(), 1);
  }
  return discovered;
}

/**
 * Full, ordered model list for a key. A pinned CONFIG.GEMINI_MODEL wins and
 * bypasses discovery; otherwise it is cached winner → discovered → static fallbacks.
 * @param {string} apiKey
 * @returns {string[]}
 */
function resolveGeminiModels(apiKey) {
  const pinned = getPinnedGeminiModel_();
  if (pinned) return [pinned];

  const ordered = [];
  const seen = {};
  const add = name => {
    const model = String(name || '').replace(/^models\//, '');
    if (!model || seen[model]) return;
    seen[model] = true;
    ordered.push(model);
  };

  add(getCachedGeminiWinner_(apiKey));
  getGeminiModelCandidates(apiKey).forEach(add);
  GEMINI_FALLBACK_MODELS.forEach(add);
  return ordered;
}

/**
 * True when a Gemini response means the key itself is unusable, so the caller
 * should skip the remaining models for that key.
 * @param {number} code
 * @param {string} body
 * @returns {boolean}
 */
function isGeminiAuthFailure_(code, body) {
  if (code === 401 || code === 403) return true;
  return code === 400 && /API[_ ]?key|credential|permission/i.test(body || '');
}

/**
 * Extract text from a Gemini generateContent response.
 * @param {string} body
 * @returns {string}
 */
function extractGeminiText_(body) {
  const parsed = JSON.parse(body);
  const candidates = parsed.candidates || [];
  for (const candidate of candidates) {
    const parts = (candidate.content && candidate.content.parts) || [];
    const text = parts
      .filter(p => p && p.text && !p.thought)
      .map(p => p.text)
      .join('')
      .trim();
    if (text) return text;
  }
  const block = parsed.promptFeedback && parsed.promptFeedback.blockReason;
  if (block) throw new Error('Gemini blocked prompt: ' + block);
  return '';
}

/**
 * Call Gemini with multi-key and multi-model fallback.
 *
 * Tries the cached winner first, then the discovered model list, then the static
 * fallbacks. A 404/429/5xx advances to the next model; an auth error advances to
 * the next key. The first model that answers is cached for the next call.
 *
 * @param {string} prompt
 * @param {{ maxTokens?: number }} [opts]
 * @returns {string} Generated text
 */
function callGemini(prompt, opts) {
  opts = opts || {};
  const keys = getGeminiApiKeys();
  if (keys.length === 0) throw new Error('No GEMINI_API_KEY configured');

  const maxTokens = opts.maxTokens || 800;
  let lastError = null;
  let attempts = 0;

  for (const apiKey of keys) {
    const models = resolveGeminiModels(apiKey);

    for (const model of models) {
      attempts++;
      try {
        const response = UrlFetchApp.fetch(
          GEMINI_MODELS_ENDPOINT +
            '/' +
            encodeURIComponent(model) +
            ':generateContent?key=' +
            encodeURIComponent(apiKey),
          {
            method: 'post',
            headers: { 'Content-Type': 'application/json' },
            payload: JSON.stringify({
              contents: [{ parts: [{ text: prompt }] }],
              generationConfig: { maxOutputTokens: maxTokens, temperature: 0.7 },
            }),
            muteHttpExceptions: true,
          }
        );

        const code = response.getResponseCode();
        const body = response.getContentText();

        if (code === 200) {
          const text = extractGeminiText_(body);
          if (text) {
            rememberGeminiWinner_(apiKey, model);
            aiLog_('[AI] Gemini model ' + model + ' answered');
            return text;
          }
          lastError = new Error('Gemini ' + model + ' returned an empty response');
          aiLog_('[WARN] ' + lastError.message + ', trying next model...');
          continue;
        }

        lastError = new Error(
          'Gemini ' + model + ' HTTP ' + code + ': ' + String(body || '').slice(0, 200)
        );
        if (code === 404) forgetGeminiWinner_(apiKey);
        aiLog_('[WARN] ' + lastError.message + ', trying next...');

        if (isGeminiAuthFailure_(code, body)) break;
      } catch (err) {
        lastError = err;
        aiLog_('[WARN] Gemini ' + model + ' failed (' + err.message + '), trying next...');
      }
    }
  }

  throw new Error(
    'All ' +
      keys.length +
      ' Gemini key(s) failed after ' +
      attempts +
      ' attempt(s): ' +
      (lastError ? lastError.message : 'unknown error')
  );
}

// ════════════════════════════════════════════════════════════════════════════
// FREE LLM API (OpenAI-compatible, self-hosted)
// ════════════════════════════════════════════════════════════════════════════

/**
 * Call FreeLLMAPI (OpenAI-compatible).
 * @param {string} prompt
 * @param {{ maxTokens?: number }} [opts]
 * @returns {string} Generated text
 */
function callFreeLLM(prompt, opts) {
  opts = opts || {};
  const url = CONFIG.FREE_LLM_API_URL;
  const apiKeys = getFreeLLMApiKeys();
  const model = CONFIG.FREE_LLM_MODEL;
  const maxTokens = opts.maxTokens || 800;

  if (!url) throw new Error('FreeLLMAPI URL not configured');
  if (!apiKeys.length) throw new Error('FREE_LLM_API_KEY not configured in Script Properties');

  let lastError = null;
  for (const apiKey of apiKeys) {
    const response = UrlFetchApp.fetch(url, {
      method: 'post',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': 'Bearer ' + apiKey,
      },
      payload: JSON.stringify({
        model: model,
        messages: [{ role: 'user', content: prompt }],
        max_tokens: maxTokens,
        temperature: 0.7,
      }),
      muteHttpExceptions: true,
    });

    const code = response.getResponseCode();
    const body = response.getContentText();

    if (code === 401 || code === 403 || code === 429) {
      lastError = new Error('FreeLLMAPI HTTP ' + code + ': ' + body);
      continue;
    }
    if (code !== 200) {
      throw new Error('FreeLLMAPI HTTP ' + code + ': ' + body);
    }

    const parsed = JSON.parse(body);
    const text = parsed.choices?.[0]?.message?.content?.trim();
    if (!text) throw new Error('FreeLLMAPI: empty response');
    return text;
  }
  throw lastError || new Error('FreeLLMAPI: all keys failed');
}

// ════════════════════════════════════════════════════════════════════════════
// OPENROUTER API (OpenAI-compatible)
// ════════════════════════════════════════════════════════════════════════════

/**
 * Call OpenRouter API.
 * @param {string} prompt
 * @param {{ maxTokens?: number }} [opts]
 * @returns {string} Generated text
 */
function callOpenRouter(prompt, opts) {
  opts = opts || {};
  const apiKeys = getOpenRouterApiKeys();
  const model = CONFIG.OPENROUTER_MODEL || 'inclusionai/ling-3.0-flash:free';
  const url = CONFIG.OPENROUTER_API_URL || 'https://openrouter.ai/api/v1/chat/completions';
  const maxTokens = opts.maxTokens || 800;

  if (!apiKeys.length) throw new Error('OPENROUTER_API_KEY not configured in Script Properties');

  let lastError = null;
  for (const apiKey of apiKeys) {
    const response = UrlFetchApp.fetch(
      url,
      {
        method: 'post',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': 'Bearer ' + apiKey,
          'HTTP-Referer': 'https://script.google.com',
          'X-Title': 'script.google',
        },
        payload: JSON.stringify({
          model: model,
          messages: [{ role: 'user', content: prompt }],
          max_tokens: maxTokens,
          temperature: 0.7,
        }),
        muteHttpExceptions: true,
      }
    );

    const code = response.getResponseCode();
    const body = response.getContentText();

    if (code === 401 || code === 403 || code === 429) {
      lastError = new Error('OpenRouter HTTP ' + code + ': ' + body);
      continue;
    }
    if (code !== 200) {
      throw new Error('OpenRouter HTTP ' + code + ': ' + body);
    }

    const parsed = JSON.parse(body);
    const text = parsed.choices?.[0]?.message?.content?.trim();
    if (!text) throw new Error('OpenRouter: empty response');
    return text;
  }
  throw lastError || new Error('OpenRouter: all keys failed');
}

// ════════════════════════════════════════════════════════════════════════════
// WATERFALL — Gemini → FreeLLMAPI → OpenRouter → fallback template
// ════════════════════════════════════════════════════════════════════════════

/**
 * Waterfall: try Gemini first, then FreeLLMAPI, then OpenRouter.
 * @param {string} prompt
 * @param {{ maxTokens?: number }} [opts]
 * @returns {string} Generated text
 */
function callAI(prompt, opts) {
  opts = opts || {};

  // 1. Try Gemini (multi-key)
  try {
    const text = callGemini(prompt, opts);
    aiLog_('[AI] Gemini success');
    return text;
  } catch (err) {
    aiLog_('[WARN] Gemini failed: ' + err.message + ', falling back to FreeLLMAPI');
  }

  // 2. Try FreeLLMAPI
  try {
    const text = callFreeLLM(prompt, opts);
    aiLog_('[AI] FreeLLMAPI success');
    return text;
  } catch (err) {
    aiLog_('[WARN] FreeLLMAPI failed: ' + err.message + ', falling back to OpenRouter');
  }

  // 3. Try OpenRouter
  try {
    const text = callOpenRouter(prompt, opts);
    aiLog_('[AI] OpenRouter success');
    return text;
  } catch (err) {
    aiLog_('[WARN] OpenRouter failed: ' + err.message);
  }

  // 4. All failed
  throw new Error('All AI providers failed');
}
