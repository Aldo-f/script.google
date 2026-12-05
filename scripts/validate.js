#!/usr/bin/env node
/**
 * Local validation script for Google Apps Script projects.
 * Run with: npm run validate
 */
import { readFileSync, readdirSync } from 'fs';
import { join } from 'path';

const PROJECTS = ['LabelReminder', 'FollowUpReminder'];

// Shared functions deployed to both projects via shared/AIProviders.gs
const SHARED_FUNCTIONS = [
  'getGeminiApiKeys', 'getFreeLLMApiKey',
  'callFreeLLM', 'callGemini', 'callAI'
];

const REQUIRED_FUNCTIONS = {
  LabelReminder: [
    'checkReminders', 'autoPauseOnReply', 'previewReminders', 'dryRun',
    'sendReminder', 'generateReminderText', 'setup'
  ],
  FollowUpReminder: [
    'checkDigests', 'checkEscalations', 'processFollowUps', 'collectPending',
    'sendDigest', 'sendEscalation', 'rewriteProse', 'composeBody', 'setup', 'syncLabels',
    'previewPending', 'dryRun', 'testEscalationDraft', 'buildCombinedPdf',
    'buildFallbackDigest', 'buildGroupedOverview', 'buildEscalationBody',
    'extractMailContext', 'extractLocation', 'extractComplaint', 'extractTicketCode',
    'hasReply', 'hasCrossThreadReply', 'getLabeledThreadIds', 'daysAgo', 'formatDate'
  ],
};

function checkSyntax(filePath) {
  const code = readFileSync(filePath, 'utf8');
  try {
    // Basic syntax check - wrap in function to catch errors
    new Function(`
      const console = { log: () => {} };
      const Logger = { log: () => {} };
      const PropertiesService = { getScriptProperties: () => ({ getProperty: () => '' }) };
      const ScriptApp = { getProjectTriggers: () => [], newTrigger: () => ({ timeBased: () => ({ everyHours: () => ({ create: () => {} }) }) }) };
      const GmailApp = { search: () => [], getUserLabels: () => [], getUserLabelByName: () => null, createLabel: () => ({ addLabel: () => {}, removeLabel: () => {}, getName: () => '' }), createDraft: () => {}, sendEmail: () => {} };
      const UrlFetchApp = { fetch: () => ({ getResponseCode: () => 200, getContentText: () => '{}' }) };
      const DriveApp = { getFileById: () => ({ getAs: () => ({ setName: () => {} }), setTrashed: () => {} }) };
      const DocumentApp = { create: () => ({ getId: () => '', getBody: () => ({ appendParagraph: () => ({ setHeading: () => {} }), appendPageBreak: () => {}, appendHorizontalRule: () => {}, saveAndClose: () => {} }) }) };
      const HtmlService = { createHtmlOutput: () => ({ getAs: () => ({ setName: () => {} }) }) };
      const Utilities = { formatDate: () => '' };
      ${code}
    `);
    return { ok: true };
  } catch (err) {
    return { ok: false, error: err.message };
  }
}

function checkFunctions(project, code) {
  const missing = [];
  for (const fn of REQUIRED_FUNCTIONS[project]) {
    if (!code.includes(`function ${fn}`)) {
      missing.push(fn);
    }
  }
  return missing;
}

function checkConfig(code) {
  return code.includes('CONFIG =');
}

function main() {
  let allOk = true;

  // 1. Validate shared/ directory
  const sharedDir = join(process.cwd(), 'shared');
  console.log('\n📦 Validating shared/AIProviders.gs...');
  try {
    const sharedFiles = readdirSync(sharedDir).filter(f => f.endsWith('.gs'));
    for (const file of sharedFiles) {
      const filePath = join(sharedDir, file);
      const code = readFileSync(filePath, 'utf8');
      console.log(`  Checking ${file}...`);
      const syntax = checkSyntax(filePath);
      if (!syntax.ok) {
        console.error(`    ❌ Syntax error: ${syntax.error}`);
        allOk = false;
      } else {
        console.log(`    ✅ Syntax OK`);
      }
      for (const fn of SHARED_FUNCTIONS) {
        if (!code.includes(`function ${fn}`)) {
          console.error(`    ❌ Missing shared function: ${fn}`);
          allOk = false;
        }
      }
      console.log(`    ✅ Shared functions present`);
    }
  } catch (err) {
    console.error(`  ❌ Could not read shared/: ${err.message}`);
    allOk = false;
  }

  // 1b. Project copies of AIProviders.gs must match shared/ exactly.
  const sharedProviders = join(process.cwd(), 'shared', 'AIProviders.gs');
  console.log('\n🔗 Checking generated AIProviders.gs copies...');
  for (const project of PROJECTS) {
    const localPath = join(process.cwd(), project, 'AIProviders.gs');
    try {
      const same = readFileSync(localPath, 'utf8') === readFileSync(sharedProviders, 'utf8');
      if (same) {
        console.log(`  ✅ ${project}/AIProviders.gs matches shared/`);
      } else {
        console.error(`  ❌ ${project}/AIProviders.gs differs from shared/ — run: node scripts/sync-ai-providers.js`);
        allOk = false;
      }
    } catch (err) {
      console.error(`  ❌ Could not compare ${project}/AIProviders.gs: ${err.message}`);
      allOk = false;
    }
  }

  // 2. Validate each project
  for (const project of PROJECTS) {
    const dir = join(process.cwd(), project);
    const files = readdirSync(dir).filter(f => f.endsWith('.gs'));

    console.log(`\n📦 Validating ${project}...`);

    for (const file of files) {
      const filePath = join(dir, file);
      console.log(`  Checking ${file}...`);

      // Syntax check
      const syntax = checkSyntax(filePath);
      if (!syntax.ok) {
        console.error(`    ❌ Syntax error: ${syntax.error}`);
        allOk = false;
      } else {
        console.log(`    ✅ Syntax OK`);
      }

      // Function check: scan all .gs files since functions are now in src/ modules
      {
        const code = readFileSync(filePath, 'utf8');
        const missing = checkFunctions(project, code);
        if (missing.length > 0 && file === 'Code.gs') {
          console.error(`    ❌ Missing functions in Code.gs: ${missing.join(', ')}`);
          allOk = false;
        } else if (missing.length > 0) {
          console.log(`    ℹ️  Functions in ${file} (not in Code.gs): ${missing.join(', ')}`);
        }

        if (file === 'Code.gs') {
          const code = readFileSync(filePath, 'utf8');
          if (!checkConfig(code)) {
            console.error(`    ❌ Missing CONFIG object`);
            allOk = false;
          } else {
            console.log(`    ✅ CONFIG object present`);
          }
        }
      }
    }
  }

  console.log(`\n${allOk ? '✅ All checks passed!' : '❌ Some checks failed'}`);
  process.exit(allOk ? 0 : 1);
}

main();