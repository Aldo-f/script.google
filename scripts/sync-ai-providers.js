#!/usr/bin/env node
/**
 * Copy shared/AIProviders.gs into each GAS project before pushing.
 * `shared/` is the single source of truth; the per-project copies are
 * generated and must stay byte-identical (validate.js enforces it).
 *
 * Usage: node scripts/sync-ai-providers.js [project ...]
 */
import { readFileSync, writeFileSync, existsSync } from 'fs';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const SOURCE = join(ROOT, 'shared', 'AIProviders.gs');
const PROJECTS = ['LabelReminder', 'FollowUpReminder'];

const requested = process.argv.slice(2).filter((arg) => !arg.startsWith('-'));
const targets = requested.length > 0
  ? PROJECTS.filter((project) => requested.includes(project))
  : PROJECTS;

if (targets.length === 0) {
  console.error(`Unknown project(s): ${requested.join(', ')}. Expected: ${PROJECTS.join(', ')}`);
  process.exit(1);
}

const source = readFileSync(SOURCE, 'utf8');

for (const project of targets) {
  const target = join(ROOT, project, 'AIProviders.gs');
  const previous = existsSync(target) ? readFileSync(target, 'utf8') : null;
  if (previous === source) {
    console.log(`up to date: ${project}/AIProviders.gs`);
    continue;
  }
  writeFileSync(target, source);
  console.log(`synced: ${project}/AIProviders.gs <- shared/AIProviders.gs`);
}

process.exit(0);
