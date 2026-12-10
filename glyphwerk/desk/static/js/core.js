// Glyphwerk Studio – core: API access, DOM helper, icons, toasts, dialogs, shared state.

export const SITZUNG = document.querySelector('meta[name="glyphwerk-token"]')?.content || '';

/* ------------------------------------------------------------------ API */
export class ApiError extends Error {
  constructor(msg, status, data) { super(msg); this.status = status; this.data = data; }
}

export async function api(path, body, opts = {}) {
  // body === null: POST without a body. Some handlers never read the body; a leftover "{}" would
  // otherwise sit in the keep-alive connection and spoil the next request.
  const init = { method: body === undefined ? (opts.method || 'GET') : 'POST', headers: { 'X-Glyphwerk-Token': SITZUNG } };
  if (body !== undefined && body !== null) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
  if (opts.signal) init.signal = opts.signal;
  let res;
  try { res = await fetch('/api/' + path, init); }
  catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new ApiError('Keine Verbindung zum Studio-Server', 0);
  }
  if (res.status === 204) return null;
  let data = null;
  const txt = await res.text();
  try { data = txt ? JSON.parse(txt) : null; } catch { data = { error: txt }; }
  if (!res.ok) throw new ApiError((data && data.error) || `HTTP ${res.status}`, res.status, data);
  return data;
}

export const imgUrl = (path, params = {}) => {
  const q = new URLSearchParams({ ...params, t: SITZUNG });
  return '/api/' + path + '?' + q.toString();
};

/* ------------------------------------------------------------------ DOM */
export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
      else if (k === 'dataset') Object.assign(el.dataset, v);
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else if (k === 'html') el.innerHTML = v;
      else if (k === 'value') el.value = v;
      else if (k in el && typeof v !== 'string' && k !== 'list') el[k] = v;
      else if (v === true) el.setAttribute(k, '');
      else el.setAttribute(k, v);
    }
  }
  append(el, kids);
  return el;
}
function append(el, kids) {
  for (const k of kids) {
    if (k === null || k === undefined || k === false) continue;
    if (Array.isArray(k)) append(el, k);
    else el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}
// Our views build children with `cond ? node : null`; let append()/prepend() skip empty slots instead of printing "null".
for (const proto of [Element.prototype, DocumentFragment.prototype]) {
  for (const m of ['append', 'prepend']) {
    const orig = proto[m];
    proto[m] = function (...kids) { return orig.apply(this, kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false)); };
  }
}
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export const clear = (el) => { while (el.firstChild) el.firstChild.remove(); return el; };

/* ------------------------------------------------------------------ icons (16px grid, stroke) */
const P = {
  search: '<circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5L14 14"/>',
  chevron: '<path d="M4 6l4 4 4-4"/>',
  chevronR: '<path d="M6 4l4 4-4 4"/>',
  pause: '<path d="M5 3v10M11 3v10"/>',
  play: '<path d="M4.5 2.8v10.4L13 8z" fill="currentColor" stroke="none"/>',
  reset: '<path d="M3 8a5 5 0 1 0 1.6-3.7"/><path d="M3 2.5v3h3"/>',
  camera: '<rect x="1.5" y="4" width="13" height="9" rx="1"/><circle cx="8" cy="8.5" r="2.5"/><path d="M5.5 4l1-2h3l1 2"/>',
  disk: '<path d="M2.5 2.5h9l2 2v9h-11z"/><path d="M5 2.5v3.5h5V2.5M5 13.5v-4h6v4"/>',
  expand: '<path d="M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10"/>',
  plus: '<path d="M8 3v10M3 8h10"/>',
  more: '<circle cx="3.5" cy="8" r="1" fill="currentColor"/><circle cx="8" cy="8" r="1" fill="currentColor"/><circle cx="12.5" cy="8" r="1" fill="currentColor"/>',
  folder: '<path d="M1.5 3.5h5l1.5 1.5h6.5v8h-13z"/>',
  close: '<path d="M4 4l8 8M12 4l-8 8"/>',
  rewind: '<path d="M8 4L3 8l5 4zM14 4L9 8l5 4z"/>',
  check: '<path d="M3 8.5l3 3 7-7"/>',
  warn: '<path d="M8 2l6.5 11.5h-13z"/><path d="M8 6.5v3.5M8 11.8v.4"/>',
  undo: '<path d="M5 3L2 6l3 3"/><path d="M2 6h7.5a4 4 0 0 1 0 8H6"/>',
  export: '<path d="M8 10V2M5 5l3-3 3 3"/><path d="M2.5 9v4.5h11V9"/>',
  import: '<path d="M8 2v8M5 7l3 3 3-3"/><path d="M2.5 9v4.5h11V9"/>',
  refresh: '<path d="M13 3.5v3.5H9.5"/><path d="M12.6 7A5 5 0 1 0 13 10"/>',
  grip: '<circle cx="6" cy="4" r=".9" fill="currentColor"/><circle cx="10" cy="4" r=".9" fill="currentColor"/><circle cx="6" cy="8" r=".9" fill="currentColor"/><circle cx="10" cy="8" r=".9" fill="currentColor"/><circle cx="6" cy="12" r=".9" fill="currentColor"/><circle cx="10" cy="12" r=".9" fill="currentColor"/>',
  trash: '<path d="M3 4.5h10M6.5 4.5V2.5h3v2M4.5 4.5l.7 9h5.6l.7-9"/>',
  pin: '<path d="M8 14v-4M4.5 10h7l-1.5-2.5V3h-4v4.5z"/>',
  eye: '<path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/>',
  link: '<path d="M7 9a2.5 2.5 0 0 0 3.5 0l2.5-2.5A2.5 2.5 0 0 0 9.5 3L8.5 4"/><path d="M9 7a2.5 2.5 0 0 0-3.5 0L3 9.5A2.5 2.5 0 0 0 6.5 13l1-1"/>',
  stop: '<rect x="4" y="4" width="8" height="8" fill="currentColor" stroke="none"/>',
  grid: '<rect x="2.5" y="2.5" width="4.5" height="4.5"/><rect x="9" y="2.5" width="4.5" height="4.5"/><rect x="2.5" y="9" width="4.5" height="4.5"/><rect x="9" y="9" width="4.5" height="4.5"/>',
  list: '<path d="M2.5 4h11M2.5 8h11M2.5 12h11"/>',
  rom: '<rect x="3" y="1.5" width="10" height="13" rx="1"/><path d="M5.5 4.5h5v4h-5zM5.5 14.5v-2M8 14.5v-2M10.5 14.5v-2"/>',
  bolt: '<path d="M9 1.5L3.5 9H8l-1 5.5L12.5 7H8z"/>',
  edit: '<path d="M10.5 2.5l3 3-8 8h-3v-3z"/>',
  text: '<path d="M3 3.5h10M8 3.5v9"/>',
  user: '<circle cx="8" cy="5.5" r="2.7"/><path d="M2.5 14c.8-3 3-4.3 5.5-4.3S12.7 11 13.5 14"/>',
  image: '<rect x="2" y="2.5" width="12" height="11"/><path d="M2 11l3.5-3.5 3 3 2-2L14 12"/>',
  shield: '<path d="M8 1.8l5.2 2v4c0 3.3-2.3 5.4-5.2 6.4-2.9-1-5.2-3.1-5.2-6.4v-4z"/>',
  layers: '<path d="M8 2l6 3-6 3-6-3z"/><path d="M2 8l6 3 6-3M2 11l6 3 6-3"/>',
  key: '<circle cx="5" cy="10.5" r="2.7"/><path d="M7 8.5l6-6M11 4.5l1.5 1.5"/>',
  memory: '<rect x="3" y="3" width="10" height="10"/><path d="M6 1v2M10 1v2M6 13v2M10 13v2M1 6h2M1 10h2M13 6h2M13 10h2"/>',
  map: '<path d="M1.5 3.5l4-1.5 5 2 4-1.5v10l-4 1.5-5-2-4 1.5z"/><path d="M5.5 2v10M10.5 4v10"/>',
  lanes: '<path d="M2 3.5h12M2 8h12M2 12.5h12"/><circle cx="5" cy="3.5" r="1.2" fill="currentColor"/><circle cx="10" cy="8" r="1.2" fill="currentColor"/><circle cx="7" cy="12.5" r="1.2" fill="currentColor"/>',
};
export function icon(name, cls = '') {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  s.setAttribute('viewBox', '0 0 16 16');
  s.setAttribute('aria-hidden', 'true');
  s.setAttribute('class', 'i ' + cls);
  s.innerHTML = P[name] || '';
  return s;
}
export function hydrateIcons(root = document) {
  for (const el of $$('[data-icon]', root)) { if (!el.firstChild) el.append(icon(el.dataset.icon)); }
}

/* ------------------------------------------------------------------ formatting */
const nf = new Intl.NumberFormat('de-DE');
export const num = (n) => (n === null || n === undefined || n === '' ? '–' : nf.format(n));
export const hex = (n, w = 8) => Number(n).toString(16).toUpperCase().padStart(w, '0');
export const fmtDate = (sec) => {
  if (!sec) return '–';
  const d = new Date(sec * 1000);
  return d.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: '2-digit' }) + ' ' +
    d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
};
export const fmtSec = (s) => (Math.round(s * 10) / 10).toLocaleString('de-DE', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
export const baseName = (p) => (p || '').split(/[\\/]/).pop();
export const debounce = (fn, ms = 200) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

/* ------------------------------------------------------------------ toasts */
export function toast(msg, kind = 'ok', opts = {}) {
  const box = $('#toasts');
  const el = h('div', { class: 'toast toast-' + kind },
    icon(kind === 'err' ? 'warn' : kind === 'info' ? 'bolt' : 'check'),
    h('div', { class: 'toast-body' }, opts.title ? h('strong', null, opts.title) : null, h('span', { class: opts.mono ? 'mono' : '' }, msg)),
    h('button', { class: 'toast-x', type: 'button', 'aria-label': 'Meldung schließen', onclick: () => el.remove() }, icon('close')));
  box.append(el);
  while (box.children.length > 5) box.firstChild.remove();
  setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 250); }, opts.ms || (kind === 'err' ? 6000 : 4000));
}
export function fail(e, prefix) {
  if (e && e.name === 'AbortError') return;
  let msg = (e && e.message) || String(e);
  if (e && e.status === 409 && /Profil/i.test(msg)) msg += ' – unter „Profile“ anlegen.';
  toast((prefix ? prefix + ': ' : '') + msg, 'err');
}

/* ------------------------------------------------------------------ modal dialogs */
export function modal({ title, body, actions = [], wide = false, onClose }) {
  const layer = $('#layer');
  const prev = document.activeElement;
  const close = (v) => { wrap.remove(); document.removeEventListener('keydown', onKey, true); prev && prev.focus && prev.focus(); onClose && onClose(v); };
  const foot = h('footer', { class: 'modal-foot' }, actions.map((a) =>
    h('button', { type: a.submit ? 'submit' : 'button', class: 'btn ' + (a.kind ? 'btn-' + a.kind : ''), onclick: a.submit ? null : async (ev) => { const r = a.run ? await a.run(ev) : undefined; if (r !== false) close(a.value); } }, a.label)));
  const form = h('form', { class: 'modal' + (wide ? ' modal-wide' : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
    h('header', { class: 'modal-head' }, h('h2', null, title),
      h('button', { type: 'button', class: 'btn btn-icon btn-ghost', 'aria-label': 'Schließen', onclick: () => close(null) }, icon('close'))),
    h('div', { class: 'modal-body' }, body), foot);
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const a = actions.find((x) => x.submit);
    if (!a) return;
    const r = a.run ? await a.run(ev) : undefined;
    if (r !== false) close(a.value);
  });
  const wrap = h('div', { class: 'scrim', onmousedown: (ev) => { if (ev.target === wrap) close(null); } }, form);
  const onKey = (ev) => { if (ev.key === 'Escape') { ev.stopPropagation(); close(null); } };
  document.addEventListener('keydown', onKey, true);
  layer.append(wrap);
  const f = form.querySelector('[autofocus], input, textarea, select') || form.querySelector('.modal-foot .btn');
  f && f.focus();
  return { close, el: form };
}

export function confirmDialog({ title, text, ok = 'Bestätigen', danger = false }) {
  return new Promise((resolve) => {
    modal({ title, body: h('p', { class: 'modal-text' }, text),
      actions: [{ label: 'Abbrechen', value: false }, { label: ok, kind: danger ? 'danger' : 'primary', value: true, submit: true }],
      onClose: (v) => resolve(!!v) });
  });
}

/* ------------------------------------------------------------------ popup menu */
let openMenu = null;
export function popupMenu(x, y, items) {
  closeMenu();
  const m = h('div', { class: 'menu menu-float', role: 'menu' },
    items.map((it) => it === '-' ? h('div', { class: 'menu-sep', role: 'separator' }) :
      h('button', { type: 'button', role: 'menuitem', class: 'menu-item' + (it.danger ? ' danger' : ''), disabled: it.disabled,
        onclick: () => { closeMenu(); it.run(); } }, it.icon ? icon(it.icon) : h('span', { class: 'i' }), h('span', null, it.label),
        it.hint ? h('kbd', null, it.hint) : null)));
  document.body.append(m);
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 8) + 'px';
  m.style.top = Math.min(y, innerHeight - r.height - 8) + 'px';
  openMenu = m;
  m.querySelector('.menu-item:not([disabled])')?.focus();
  m.addEventListener('keydown', (ev) => {
    const list = $$('.menu-item:not([disabled])', m);
    const i = list.indexOf(document.activeElement);
    if (ev.key === 'ArrowDown') { ev.preventDefault(); list[(i + 1) % list.length].focus(); }
    if (ev.key === 'ArrowUp') { ev.preventDefault(); list[(i - 1 + list.length) % list.length].focus(); }
    if (ev.key === 'Escape') { closeMenu(); }
  });
  return m;
}
export function closeMenu() { if (openMenu) { openMenu.remove(); openMenu = null; } }
document.addEventListener('mousedown', (ev) => { if (openMenu && !openMenu.contains(ev.target)) closeMenu(); });

/* ------------------------------------------------------------------ shared state + events */
export const state = { status: null, cheats: null, items: null, trainers: null, route: { view: 'spielen', params: new URLSearchParams() } };
const bus = new EventTarget();
export const on = (name, fn) => bus.addEventListener(name, (e) => fn(e.detail));
export const emit = (name, detail) => bus.dispatchEvent(new CustomEvent(name, { detail }));

export function go(view, params) {
  const q = params ? '?' + new URLSearchParams(params).toString() : '';
  location.hash = '#' + view + (q.length > 1 ? q : '');
}

/* small helpers for widgets */
export function seg(options, value, onChange, label) {
  const el = h('div', { class: 'seg', role: 'radiogroup', 'aria-label': label });
  const render = (v) => {
    clear(el);
    for (const o of options) {
      const b = h('button', { type: 'button', role: 'radio', 'aria-checked': String(o.value === v), class: o.value === v ? 'on' : '',
        onclick: () => { render(o.value); onChange(o.value); } }, o.label);
      if (o.title) b.title = o.title;
      el.append(b);
    }
  };
  render(value);
  el.set = render;
  return el;
}

export function emptyNote(title, text, ...extra) {
  return h('div', { class: 'empty' }, h('p', { class: 'empty-title' }, title), text ? h('p', { class: 'empty-text' }, text) : null, ...extra);
}

export function loading(text = 'Lade …') {
  return h('div', { class: 'loading', role: 'status' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), text);
}

export function profileHint(text = 'Für Änderungen braucht diese ROM ein Hack-Profil.') {
  return h('div', { class: 'hint hint-info' }, icon('shield'), h('span', null, text + ' ',
    h('a', { href: '#profile' }, 'Profil anlegen ›')));
}
