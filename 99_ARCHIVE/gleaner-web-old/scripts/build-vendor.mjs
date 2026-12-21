// Rebuild the self-hosted Material Web bundle + icon font subset.
//
// Usage (from attachment-webhook-server/):
//   npm install --no-save --save-exact @material/web@2.5.0 esbuild@0.28.0
//   node scripts/build-vendor.mjs
//
// Writes app/static/vendor/material-web.js. The icon font subset
// (material-symbols-outlined.woff2) is fetched from Google Fonts with an
// icon_names subset; see app/static/vendor/README.md. Add new icon names to
// ICONS below (and re-run) whenever a template uses a new icon.
import { build } from 'esbuild';
import { writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const vendorDir = join(root, 'app/static/vendor');

const COMPONENTS = [
  'button/filled-button.js',
  'button/outlined-button.js',
  'button/text-button.js',
  'textfield/outlined-text-field.js',
  'dialog/dialog.js',
];

// Every Material Symbols ligature used by templates/app.js.
const ICONS = [
  'account_circle',
  'admin_panel_settings',
  'error',
  'folder_open',
  'inbox',
  'link_off',
  'search',
  'visibility',
  'visibility_off',
];

await build({
  stdin: {
    contents: COMPONENTS.map((p) => `import '@material/web/${p}';`).join('\n'),
    resolveDir: root,
    loader: 'js',
  },
  bundle: true,
  minify: true,
  format: 'esm',
  target: 'es2022',
  legalComments: 'none',
  outfile: join(vendorDir, 'material-web.js'),
});
console.log('wrote app/static/vendor/material-web.js');

const cssUrl =
  'https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined' +
  ':opsz,wght,FILL,GRAD@20..48,100..700,0..1,-50..200' +
  `&icon_names=${ICONS.join(',')}&display=block`;
const cssRes = await fetch(cssUrl, {
  headers: {
    'User-Agent':
      'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36',
  },
});
if (!cssRes.ok) throw new Error(`Google Fonts CSS failed: HTTP ${cssRes.status}`);
const css = await cssRes.text();
const fontUrl = css.match(/url\((https:[^)]+)\)/)?.[1];
if (!fontUrl) throw new Error(`no font URL in Google Fonts CSS: ${css}`);
const fontRes = await fetch(fontUrl);
if (!fontRes.ok) throw new Error(`font download failed: HTTP ${fontRes.status}`);
const font = Buffer.from(await fontRes.arrayBuffer());
if (font.subarray(0, 4).toString('latin1') !== 'wOF2') {
  throw new Error('downloaded icon font is not woff2 (bad magic bytes)');
}
await writeFile(join(vendorDir, 'material-symbols-outlined.woff2'), font);
console.log(`wrote app/static/vendor/material-symbols-outlined.woff2 (${font.length} B)`);
