// AI Providers Test Suite
// Run these in Apps Script editor to verify the waterfall logic

const TEST_CONFIG = {
  FREE_LLM_API_URL: 'https://freellm.aldof.duckdns.org/v1/chat/completions',
  FREE_LLM_API_KEY: 'freellmapi-YOUR-KEY-HERE',
  FREE_LLM_MODEL: 'auto',
  GEMINI_MODEL: 'auto',
};

// ─── Test helpers ───────────────────────────────────────────────────────────

/**
 * Fail loudly instead of silently logging, so a bad assertion stops the suite.
 */
function assertAi_(label, condition) {
  if (!condition) throw new Error('Assertion failed: ' + label);
  log('  ✓ ' + label);
}

function mockResponse_(code, body) {
  return {
    getResponseCode: function() { return code; },
    getContentText: function() { return body; },
  };
}

function okGeminiBody_(text) {
  return JSON.stringify({
    candidates: [{ content: { parts: [{ text: text }] } }],
  });
}

/**
 * Temporarily replace UrlFetchApp.fetch and PropertiesService.getScriptProperties.
 * `handler(url, params, store)` must return a mock response.
 */
function withAiMocks_(handler, fn) {
  const originalFetch = UrlFetchApp.fetch;
  const originalGetScriptProperties = PropertiesService.getScriptProperties;
  const store = {};

  UrlFetchApp.fetch = function(url, params) {
    return handler(url, params, store);
  };
  PropertiesService.getScriptProperties = function() {
    return {
      getProperty: function(key) {
        return Object.prototype.hasOwnProperty.call(store, key) ? store[key] : null;
      },
      setProperty: function(key, value) {
        store[key] = String(value);
      },
      deleteProperty: function(key) {
        delete store[key];
      },
      getKeys: function() {
        return Object.keys(store);
      },
    };
  };

  try {
    return fn(store);
  } finally {
    UrlFetchApp.fetch = originalFetch;
    PropertiesService.getScriptProperties = originalGetScriptProperties;
  }
}

function modelFromGenerateUrl_(url) {
  const match = url.match(/models\/([^:]+):generateContent/);
  return match ? decodeURIComponent(match[1]) : null;
}

/**
 * Test getGeminiApiKeys() parsing
 */
function testGetGeminiApiKeys() {
  // Mock PropertiesService
  const originalGet = PropertiesService.getScriptProperties;
  PropertiesService.getScriptProperties = function() {
    return {
      getProperty: function(key) {
        if (key === 'GEMINI_API_KEY') return 'key1, key2 ,key3,';
        return null;
      },
    };
  };

  // Reload the function (in real test, you'd import it)
  const keys = getGeminiApiKeys();
  console.assert(keys.length === 3, 'Should parse 3 keys');
  console.assert(keys[0] === 'key1', 'Key 1');
  console.assert(keys[1] === 'key2', 'Key 2');
  console.assert(keys[2] === 'key3', 'Key 3');

  PropertiesService.getScriptProperties = originalGet;
  log('✅ testGetGeminiApiKeys passed');
}

/**
 * Test comma-separated parsing for all providers.
 */
function testParseApiKeysAllProviders() {
  withAiMocks_(function() { throw new Error('no fetch expected'); }, function(store) {
    store.GEMINI_API_KEY = 'g1, g2 ,';
    store.FREE_LLM_API_KEY = 'f1,f2';
    store.OPENROUTER_API_KEY = ' o1 , o2, o3 ';
    assertAi_('gemini keys', JSON.stringify(getGeminiApiKeys()) === '["g1","g2"]');
    assertAi_('freellm keys', JSON.stringify(getFreeLLMApiKeys()) === '["f1","f2"]');
    assertAi_('openrouter keys', JSON.stringify(getOpenRouterApiKeys()) === '["o1","o2","o3"]');
    assertAi_('freellm first key', getFreeLLMApiKey() === 'f1');
    assertAi_('openrouter first key', getOpenRouterApiKey() === 'o1');
  });
  log('✅ testParseApiKeysAllProviders passed');
}

/**
 * Test FreeLLMAPI call (requires network)
 */
function testCallFreeLLM() {
  const prompt = 'Say "test ok" in exactly 3 words.';
  try {
    const result = callFreeLLM(prompt);
    log(`FreeLLMAPI result: ${result}`);
    console.assert(result.length > 0, 'Should return non-empty');
    log('✅ testCallFreeLLM passed');
  } catch (err) {
    log(`❌ testCallFreeLLM failed: ${err.message}`);
  }
}

/**
 * Test Gemini call (requires network + GEMINI_API_KEY in Script Properties)
 */
function testCallGemini() {
  const prompt = 'Say "test ok" in exactly 3 words.';
  try {
    const result = callGemini(prompt);
    log(`Gemini result: ${result}`);
    console.assert(result.length > 0, 'Should return non-empty');
    log('✅ testCallGemini passed');
  } catch (err) {
    log(`❌ testCallGemini failed: ${err.message}`);
  }
}

/**
 * Test waterfall: FreeLLMAPI → Gemini
 */
function testCallAIWaterfall() {
  const prompt = 'Say "waterfall ok" in exactly 3 words.';
  try {
    const result = callAI(prompt);
    log(`Waterfall result: ${result}`);
    console.assert(result.length > 0, 'Should return non-empty');
    log('✅ testCallAIWaterfall passed');
  } catch (err) {
    log(`❌ testCallAIWaterfall failed: ${err.message}`);
  }
}

/**
 * Test generateReminderText (LabelReminder)
 */
function testGenerateReminderText() {
  const subject = 'Test dossier ref ABC-1234';
  const snippet = 'Dit is een test melding over een gat in de weg.';
  const senderName = 'Jan Jansen';
  const lang = 'nl';

  try {
    const result = generateReminderText(subject, snippet, senderName, lang);
    log(`generateReminderText (NL): ${result.substring(0, 100)}...`);
    console.assert(result.includes('vriendelijke groeten'), 'Should have closing');
    console.assert(result.toLowerCase().includes('nederlands') || result.toLowerCase().includes('beste'), 'Should be Dutch');
    log('✅ testGenerateReminderText (NL) passed');
  } catch (err) {
    log(`❌ testGenerateReminderText (NL) failed: ${err.message}`);
  }

  // English test
  const subjectEn = 'Test case ref XYZ-5678';
  const snippetEn = 'This is a test report about a pothole.';
  const senderNameEn = 'John Doe';
  const langEn = 'en';

  try {
    const result = generateReminderText(subjectEn, snippetEn, senderNameEn, langEn);
    log(`generateReminderText (EN): ${result.substring(0, 100)}...`);
    console.assert(result.includes('Kind regards'), 'Should have English closing');
    log('✅ testGenerateReminderText (EN) passed');
  } catch (err) {
    log(`❌ testGenerateReminderText (EN) failed: ${err.message}`);
  }
}

/**
 * Test rewriteProse (FollowUpReminder) — strict prompt, no chain-of-thought
 */
function testRewriteProse() {
  const prose = `Geachte,

Hierbij een overzicht van de meldingen die ik via AWV aan uw dienst doorzond en waarop ik tot op heden nog geen reactie of statusupdate ontving:`;

  try {
    const result = rewriteProse(prose);
    log(`rewriteProse result: ${result.substring(0, 200)}...`);
    console.assert(result.length > 0, 'Should return non-empty');
    console.assert(!result.includes('```'), 'Should strip markdown fences');
    console.assert(result.length <= prose.length * 3, 'Should not exceed 3x input length');
    log('✅ testRewriteProse passed');
  } catch (err) {
    log(`❌ testRewriteProse failed: ${err.message}`);
  }
}

/**
 * Model ranking: newest stable Flash first, preview/TTS/image/embedding excluded.
 */
function testRankGeminiModels() {
  const originalPrefer = CONFIG.GEMINI_PREFER;
  try {
    CONFIG.GEMINI_PREFER = 'flash';
    const ranked = rankGeminiModels_([
      { name: 'models/gemini-3.5-flash', supportedGenerationMethods: ['generateContent'] },
      { name: 'models/gemini-3.6-flash', supportedGenerationMethods: ['generateContent'] },
      { name: 'models/gemini-3.6-flash-lite', supportedGenerationMethods: ['generateContent'] },
      { name: 'models/gemini-3.1-flash-lite', supportedGenerationMethods: ['generateContent'] },
      { name: 'models/gemini-3.9-flash-preview', supportedGenerationMethods: ['generateContent'] },
      { name: 'models/gemini-3.5-flash-preview-tts', supportedGenerationMethods: ['generateContent'] },
      { name: 'models/gemini-3.5-flash-image', supportedGenerationMethods: ['generateContent'] },
      { name: 'models/text-embedding-004', supportedGenerationMethods: ['embedContent'] },
      { name: 'models/gemini-3-pro', supportedGenerationMethods: ['generateContent'] },
    ]);

    assertAi_('newest flash ranks first', ranked[0] === 'gemini-3.6-flash');
    assertAi_('full flash beats flash-lite on same version', ranked[1] === 'gemini-3.6-flash-lite');
    assertAi_('older versions still included', ranked.indexOf('gemini-3.5-flash') > 0);
    assertAi_('flash-lite only versions included', ranked.indexOf('gemini-3.1-flash-lite') > 0);
    assertAi_('preview excluded', ranked.indexOf('gemini-3.9-flash-preview') === -1);
    assertAi_('tts excluded', ranked.indexOf('gemini-3.5-flash-preview-tts') === -1);
    assertAi_('image excluded', ranked.indexOf('gemini-3.5-flash-image') === -1);
    assertAi_('embedding excluded', ranked.indexOf('text-embedding-004') === -1);
    assertAi_('non-flash excluded', ranked.indexOf('gemini-3-pro') === -1);

    log('✅ testRankGeminiModels passed');
  } catch (err) {
    log(`❌ testRankGeminiModels failed: ${err.message}`);
  } finally {
    CONFIG.GEMINI_PREFER = originalPrefer;
  }
}

/**
 * A concrete CONFIG.GEMINI_MODEL bypasses discovery entirely.
 */
function testResolveGeminiModelsPinned() {
  const originalModel = CONFIG.GEMINI_MODEL;
  try {
    CONFIG.GEMINI_MODEL = 'gemini-4.2-flash';
    withAiMocks_(
      function() {
        throw new Error('discovery must not run for a pinned model');
      },
      function() {
        const models = resolveGeminiModels('pinned-test-key');
        assertAi_('pinned model is the only candidate', models.length === 1);
        assertAi_('pinned model id preserved', models[0] === 'gemini-4.2-flash');
      }
    );
    log('✅ testResolveGeminiModelsPinned passed');
  } catch (err) {
    log(`❌ testResolveGeminiModelsPinned failed: ${err.message}`);
  } finally {
    CONFIG.GEMINI_MODEL = originalModel;
  }
}

/**
 * Discovery excludes previews, 503/404 models fall through, and the winner is
 * cached and tried first on the next call.
 */
function testCallGeminiFallbackAndCache() {
  const originalModel = CONFIG.GEMINI_MODEL;
  CONFIG.GEMINI_MODEL = 'auto';

  try {
    const discoveryBody = JSON.stringify({
      models: [
        { name: 'models/gemini-3.8-flash', supportedGenerationMethods: ['generateContent'] },
        { name: 'models/gemini-3.7-flash', supportedGenerationMethods: ['generateContent'] },
        { name: 'models/gemini-3.6-flash', supportedGenerationMethods: ['generateContent'] },
        { name: 'models/gemini-3.5-flash', supportedGenerationMethods: ['generateContent'] },
        { name: 'models/gemini-3.5-flash-preview-tts', supportedGenerationMethods: ['generateContent'] },
        { name: 'models/gemini-3.4-flash-image', supportedGenerationMethods: ['generateContent'] },
        { name: 'models/gemini-2.5-flash', supportedGenerationMethods: ['generateContent'] },
        { name: 'models/text-embedding-004', supportedGenerationMethods: ['embedContent'] },
      ],
    });
    const generateCalls = [];
    let discoveryCalls = 0;

    withAiMocks_(
      function(url) {
        if (url.indexOf(':generateContent') === -1) {
          discoveryCalls++;
          return mockResponse_(200, discoveryBody);
        }
        const model = modelFromGenerateUrl_(url);
        generateCalls.push(model);
        if (model === 'gemini-3.6-flash') {
          return mockResponse_(200, okGeminiBody_('fallback ok'));
        }
        return mockResponse_(503, '{"error":{"status":"UNAVAILABLE"}}');
      },
      function(store) {
        store.GEMINI_API_KEY = 'cache-test-key';

        const first = callGemini('hello');
        assertAi_('fallback returns text', first === 'fallback ok');
        assertAi_(
          'models above 3.6 were tried and rejected',
          generateCalls[0] === 'gemini-3.8-flash' &&
            generateCalls[1] === 'gemini-3.7-flash' &&
            generateCalls[2] === 'gemini-3.6-flash'
        );
        assertAi_('preview/tts never requested', generateCalls.indexOf('gemini-3.5-flash-preview-tts') === -1);

        const second = callGemini('hello again');
        assertAi_('cached winner returns text', second === 'fallback ok');
        assertAi_('winner tried first on next call', generateCalls[3] === 'gemini-3.6-flash');
        assertAi_('discovery list cached', discoveryCalls === 1);
      }
    );

    log('✅ testCallGeminiFallbackAndCache passed');
  } catch (err) {
    log(`❌ testCallGeminiFallbackAndCache failed: ${err.message}`);
  } finally {
    CONFIG.GEMINI_MODEL = originalModel;
  }
}

/**
 * If models.list fails, the static fallback chain is used.
 */
function testCallGeminiDiscoveryFailureFallback() {
  const originalModel = CONFIG.GEMINI_MODEL;
  CONFIG.GEMINI_MODEL = 'auto';

  try {
    const generateCalls = [];
    withAiMocks_(
      function(url) {
        if (url.indexOf(':generateContent') === -1) {
          return mockResponse_(500, '{"error":{"status":"INTERNAL"}}');
        }
        const model = modelFromGenerateUrl_(url);
        generateCalls.push(model);
        if (model === 'gemini-flash-latest') {
          return mockResponse_(200, okGeminiBody_('static fallback ok'));
        }
        return mockResponse_(404, '{"error":{"status":"NOT_FOUND"}}');
      },
      function(store) {
        store.GEMINI_API_KEY = 'fallback-test-key';
        const result = callGemini('hello');
        assertAi_('static fallback returns text', result === 'static fallback ok');
        assertAi_('fallback alias tried first', generateCalls[0] === 'gemini-flash-latest');
      }
    );

    log('✅ testCallGeminiDiscoveryFailureFallback passed');
  } catch (err) {
    log(`❌ testCallGeminiDiscoveryFailureFallback failed: ${err.message}`);
  } finally {
    CONFIG.GEMINI_MODEL = originalModel;
  }
}

/**
 * Every key and model failing must throw so callAI falls through to FreeLLMAPI.
 */
function testCallGeminiAllKeysFail() {
  const originalModel = CONFIG.GEMINI_MODEL;
  CONFIG.GEMINI_MODEL = 'auto';

  try {
    let generateCalls = 0;
    withAiMocks_(
      function(url) {
        if (url.indexOf(':generateContent') === -1) {
          return mockResponse_(
            200,
            JSON.stringify({
              models: [
                { name: 'models/gemini-3.6-flash', supportedGenerationMethods: ['generateContent'] },
              ],
            })
          );
        }
        generateCalls++;
        return mockResponse_(503, '{"error":{"status":"UNAVAILABLE"}}');
      },
      function(store) {
        store.GEMINI_API_KEY = 'key-a,key-b';
        let threw = false;
        try {
          callGemini('hello');
        } catch (err) {
          threw = true;
          assertAi_('error mentions both keys', /All 2 Gemini key/.test(err.message));
        }
        assertAi_('all-keys failure throws', threw);
        assertAi_('tries each key and fallback model', generateCalls === 8);
      }
    );

    log('✅ testCallGeminiAllKeysFail passed');
  } catch (err) {
    log(`❌ testCallGeminiAllKeysFail failed: ${err.message}`);
  } finally {
    CONFIG.GEMINI_MODEL = originalModel;
  }
}

/**
 * Run all tests
 */
function runAllAITests() {
  log('=== AI Provider Tests ===');
  testGetGeminiApiKeys();
  testRankGeminiModels();
  testResolveGeminiModelsPinned();
  testCallGeminiFallbackAndCache();
  testCallGeminiDiscoveryFailureFallback();
  testCallGeminiAllKeysFail();
  testCallFreeLLM();
  testCallGemini();
  testCallAIWaterfall();
  testGenerateReminderText();
  testRewriteProse();
  log('=== Tests Complete ===');
}