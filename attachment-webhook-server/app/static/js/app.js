// Gleaner UI — pinned Material Web Components from esm.sh.
// Plain HTML controls remain usable if the CDN is unavailable.
//
// TODO(self-host): this executes third-party code in the authenticated origin.
// Pinning the exact version limits drift but does not remove that trust, and
// SRI cannot cover a dynamic import() module graph. To self-host: bundle the
// five components below from @material/web@2.5.0 (e.g. `npm pack` the package
// and bundle with esbuild/rollup), serve the bundle under /static/vendor/,
// point MW_BASE at it, self-host the Material Symbols font the same way, then
// tighten CSP to script-src 'self' (dropping esm.sh/fonts.googleapis.com).
const MW_BASE = 'https://esm.sh/@material/web@2.5.0';

// Material Symbols are ligatures: until the icon font loads (or if it fails),
// the raw text ("admin_panel_settings") would show. app.css keeps icons
// visibility:hidden; reveal them only once the font is actually available.
// Icons are decorative (aria-hidden, labelled controls), so if the font never
// loads they simply stay hidden instead of showing ligature text.
if (document.fonts && document.fonts.load) {
  document.fonts.load('24px "Material Symbols Outlined"')
    .then((faces) => {
      if (faces.length) document.body.classList.add('icons-ready');
    })
    .catch(() => { /* leave icons hidden */ });
}

// Only import components the pages actually use — one bad import would break
// the whole module, and unused components just add weight.
const COMPONENTS = [
  'button/filled-button.js',
  'button/outlined-button.js',
  'button/text-button.js',
  'textfield/outlined-text-field.js',
  'dialog/dialog.js',
];

let materialReady = false;

async function loadMaterial() {
  await Promise.all(COMPONENTS.map((path) => import(`${MW_BASE}/${path}`)));
  materialReady = true;
  // Forms rely on native validation (no novalidate). In Material mode the
  // native input is display:none, and an invalid hidden control blocks
  // submission silently ("not focusable"). Move the constraints to the
  // visible Material field and relax the hidden native input; its value is
  // kept in sync and is still what gets submitted.
  document.querySelectorAll('[data-sync-to]').forEach((visual) => {
    const native = document.getElementById(visual.dataset.syncTo);
    if (!native) return;
    if (native.required) visual.required = true;
    native.removeAttribute('required');
    if (native.type === 'email') native.type = 'text';
  });
  document.body.classList.add('mw-ready');
  return true;
}

loadMaterial().catch((err) => {
  console.warn('Gleaner: Material Web Components unavailable, using HTML fallbacks.', err);
});

// Keep the visible Material field and the real (hidden) form input in sync in
// both directions — only the native input is actually submitted.
document.querySelectorAll('[data-sync-to]').forEach((visual) => {
  const native = document.getElementById(visual.dataset.syncTo);
  if (!native) return;
  const toVisual = () => { visual.value = native.value; };
  const toNative = () => { native.value = visual.value; };
  native.addEventListener('input', toVisual);
  native.addEventListener('change', toVisual);
  visual.addEventListener('input', toNative);
  visual.addEventListener('change', toNative);
  toVisual();
});

// Show / hide token fields.
document.querySelectorAll('[data-reveal]').forEach((button) => {
  button.addEventListener('click', () => {
    const input = document.getElementById(button.dataset.reveal);
    if (!input) return;
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    const visual = document.querySelector(`[data-sync-to="${button.dataset.reveal}"]`);
    if (visual) visual.type = input.type;
    const icon = button.querySelector('.material-symbols-outlined');
    if (icon) icon.textContent = show ? 'visibility_off' : 'visibility';
    button.setAttribute('aria-label', show ? 'Hide token' : 'Show token');
    button.setAttribute('title', show ? 'Hide token' : 'Show token');
  });
});

// Client-side archive search.
const search = document.getElementById('archive-search');
if (search) {
  const cards = Array.from(document.querySelectorAll('.item-card'));
  const empty = document.getElementById('no-results');
  search.addEventListener('input', () => {
    const query = search.value.trim().toLowerCase();
    let visible = 0;
    cards.forEach((card) => {
      const match = !query || (card.dataset.search || '').includes(query);
      card.hidden = !match;
      if (match) visible += 1;
    });
    if (empty) empty.hidden = visible !== 0;
  });
}

// Confirm destructive actions.
let pendingForm = null;
let confirmDialog = null;
let confirmHeading = null;
let confirmMessage = null;

function buildDialog() {
  confirmDialog = document.createElement('md-dialog');
  // md-dialog expects headline/content/actions slots; unslotted children all
  // land in the content slot and lose the dialog's layout and semantics.
  confirmDialog.innerHTML = `
    <div slot="headline" id="confirm-title">Please confirm</div>
    <div slot="content"><p id="confirm-message"></p></div>
    <div slot="actions">
      <md-text-button id="confirm-cancel">Cancel</md-text-button>
      <md-filled-button id="confirm-accept">Confirm</md-filled-button>
    </div>`;
  document.body.appendChild(confirmDialog);
  confirmHeading = confirmDialog.querySelector('#confirm-title');
  confirmMessage = confirmDialog.querySelector('#confirm-message');
  confirmDialog.querySelector('#confirm-cancel').addEventListener('click', () => {
    pendingForm = null;
    confirmDialog.close();
  });
  confirmDialog.querySelector('#confirm-accept').addEventListener('click', () => {
    const form = pendingForm;
    pendingForm = null;
    confirmDialog.close();
    if (form) { const c = form.querySelector('[name=confirmed]'); if (c) c.value = '1'; form.submit(); }
  });
  confirmDialog.addEventListener('close', () => { pendingForm = null; });
}

document.querySelectorAll('[data-confirm]').forEach((button) => {
  button.addEventListener('click', (event) => {
    event.preventDefault();
    const form = button.closest('form');
    if (!form) return;
    const message = button.getAttribute('data-confirm') || 'Are you sure?';
    if (!materialReady || !window.customElements.get('md-dialog')) {
      if (window.confirm(message)) { const c = form.querySelector('[name=confirmed]'); if (c) c.value = '1'; form.submit(); }
      return;
    }
    if (!confirmDialog) buildDialog();
    pendingForm = form;
    if (confirmHeading) confirmHeading.textContent = 'Please confirm';
    if (confirmMessage) confirmMessage.textContent = message;
    confirmDialog.show();
  });
});
