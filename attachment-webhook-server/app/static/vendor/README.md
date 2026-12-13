# Vendored frontend assets

Self-hosted so the authenticated UI executes no third-party code and the CSP
can stay `script-src 'self'` (Cubic review finding #10 on PR #1).

| File | Source | License |
| --- | --- | --- |
| `material-web.js` | `@material/web@2.5.0` (filled/outlined/text buttons, outlined text field, dialog) bundled with esbuild 0.28.0, minified ESM | Apache-2.0 — see `LICENSE-material-web.txt` |
| `material-symbols-outlined.woff2` | Material Symbols Outlined variable font (opsz 20..48, wght 100..700, FILL 0..1, GRAD -50..200), subset to the icons the templates use | Apache-2.0 (Google Material Symbols) |

## Rebuild

From `attachment-webhook-server/`:

```bash
npm install --no-save --save-exact @material/web@2.5.0 esbuild@0.28.0
node scripts/build-vendor.mjs
```

The script rewrites both files. When a template starts using a new icon, add
its ligature name to `ICONS` in `scripts/build-vendor.mjs` and re-run —
otherwise that icon renders as hidden ligature text. When upgrading Material
Web, bump the pinned version in the script header, this file, `AGENTS.md`,
and the webhook `README.md`, then re-run and commit the new bundle.
