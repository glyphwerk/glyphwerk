// Prüfen: compare the ROM's names with the official names from local PokéAPI data.
import { api, h, $, clear, icon, imgUrl, toast, fail, state, on, emit, num, emptyNote, loading, seg } from './core.js';

const KINDS = [{ value: 'items', label: 'Items' }, { value: 'species', label: 'Pokémon' }, { value: 'moves', label: 'Attacken' }, { value: 'abilities', label: 'Fähigkeiten' }];
const CATS = [
  { key: 'offiziell', label: 'offiziell', cls: 'c-ok' },
  { key: 'abgekuerzt', label: 'abgekürzt', cls: 'c-info' },
  { key: 'englisch', label: 'englisch', cls: 'c-warn' },
  { key: 'fremd', label: 'fremd', cls: 'c-err' },
  { key: 'leer', label: 'leer', cls: 'c-mute' },
];
let root, statusBox, summary, detail, kind = 'items', results = {}, busy = false, filterArt = '';

export function mount(el) {
  root = el;
  statusBox = h('div', { class: 'api-status' });
  summary = h('div', { class: 'check-summary' });
  detail = h('div', { class: 'check-detail' });
  root.append(h('div', { class: 'page' },
    h('div', { class: 'viewbar' }, h('h1', { class: 'view-title' }, 'Prüfen'), h('span', { class: 'muted' }, 'Namen der ROM gegen die offiziellen deutschen Namen (PokéAPI)'),
      h('span', { class: 'spacer' }),
      h('a', { class: 'btn', href: imgUrl('pokeapi/glossary', { lang: 'de' }), download: 'glossar_de.csv' }, icon('import'), 'Glossar als CSV')),
    statusBox, summary, detail));
  on('rom-changed', () => { results = {}; });
}

export function show() { renderStatus(); loadAll(); }

function haveAny() { const p = state.status?.pokeapi || {}; return Object.values(p).some(Boolean); }

function renderStatus() {
  const p = state.status?.pokeapi || {};
  clear(statusBox).append(
    h('div', { class: 'api-files' }, KINDS.map((k) => h('span', { class: 'api-file' + (p[k.value] ? ' ok' : '') }, h('span', { class: 'dot ' + (p[k.value] ? 'dot-on' : 'dot-off') }), k.label, h('span', { class: 'muted' }, p[k.value] ? 'vorhanden' : 'fehlt')))),
    h('span', { class: 'spacer' }),
    h('button', { type: 'button', class: 'btn' + (haveAny() ? '' : ' btn-primary'), disabled: busy, onclick: fetchData }, icon('refresh'), haveAny() ? 'Daten neu laden' : 'Daten laden'),
    busy ? h('div', { class: 'indet', role: 'progressbar', 'aria-label': 'PokéAPI-Daten werden geladen' }) : null);
}

async function fetchData() {
  busy = true; renderStatus();
  try {
    await api('pokeapi/fetch', null);
    toast('PokéAPI-Daten geladen');
    results = {};
    emit('refresh-status');
    await new Promise((r) => setTimeout(r, 300));
  } catch (e) { fail(e, 'PokéAPI'); }
  busy = false; renderStatus(); loadAll();
}

async function loadAll() {
  if (!haveAny()) {
    renderSummary();
    clear(detail).append(h('div', { class: 'check-empty' },
      h('div', { class: 'check-steps' },
        step('1', 'Daten laden', 'Holt die offiziellen Namen aller Sprachen einmal von PokéAPI (einige Sekunden). Danach liegt alles lokal.'),
        step('2', 'Vergleichen', 'Jeder Name der ROM wird gegen den offiziellen deutschen Namen gehalten – für Items, Pokémon, Attacken und Fähigkeiten.'),
        step('3', 'Nacharbeiten', 'Abweichungen landen in einer Tabelle; das Glossar gibt es als CSV für Übersetzung und Prüfung.')),
      h('div', { class: 'check-cta' },
        h('button', { type: 'button', class: 'btn btn-primary', disabled: busy, onclick: fetchData }, icon('refresh'), 'Daten jetzt laden'),
        h('span', { class: 'muted small' }, 'Braucht einmal Netz. Ohne Daten bleibt der Rest des Studios voll nutzbar.')),
      legend()));
    return;
  }
  const p = state.status?.pokeapi || {};
  clear(summary).append(loading('Vergleiche Namen …'));
  await Promise.all(KINDS.filter((k) => p[k.value] && !results[k.value]).map(async (k) => {
    try { results[k.value] = await api(`pokeapi/check?kind=${k.value}&lang=de`); } catch (e) { results[k.value] = { error: e.message }; }
  }));
  renderSummary();
  renderDetail();
}

function renderSummary() {
  const p = state.status?.pokeapi || {};
  clear(summary);
  for (const k of KINDS) {
    const r = results[k.value];
    const row = h('button', { type: 'button', class: 'check-row' + (kind === k.value ? ' sel' : ''), 'aria-pressed': String(kind === k.value), onclick: () => { kind = k.value; filterArt = ''; renderSummary(); renderDetail(); } },
      h('span', { class: 'check-kind' }, k.label));
    if (!p[k.value]) row.append(h('span', { class: 'stack-wrap' }, h('span', { class: 'stack stack-empty', 'aria-hidden': 'true' }), h('span', { class: 'muted small' }, 'noch keine Daten – Vergleich nach dem Laden')));
    else if (!r) row.append(h('span', { class: 'muted' }, '…'));
    else if (r.error) row.append(h('span', { class: 'err' }, r.error));
    else row.append(stack(r.counts));
    summary.append(row);
  }
}

function step(n, title, text) {
  return h('div', { class: 'check-step' }, h('span', { class: 'step-num mono' }, n), h('div', null, h('strong', null, title), h('p', { class: 'muted' }, text)));
}
const ART_TEXT = {
  offiziell: 'stimmt mit dem offiziellen Namen überein',
  abgekuerzt: 'offizieller Name, aber auf die Feldlänge gekürzt',
  englisch: 'steht noch auf Englisch',
  fremd: 'weder offiziell noch englisch – eigene Schreibweise oder Fehler',
  leer: 'kein Name im Eintrag',
};
function legend() {
  return h('dl', { class: 'check-legend' }, CATS.map((c) => [h('dt', null, h('i', { class: 'sw ' + c.cls }), c.label), h('dd', null, ART_TEXT[c.key])]));
}

function stack(c) {
  const total = CATS.reduce((s, x) => s + (c[x.key] || 0), 0) || 1;
  return h('span', { class: 'stack-wrap' },
    h('span', { class: 'stack', 'aria-hidden': 'true' }, CATS.map((x) => c[x.key] ? h('span', { class: 'seg-' + x.cls, style: { flexGrow: String(c[x.key]) } }) : null)),
    h('span', { class: 'stack-nums' }, CATS.map((x) => h('span', { class: 'stack-num' }, h('i', { class: 'sw ' + x.cls }), h('span', { class: 'tnum' }, num(c[x.key] || 0)), ' ', x.label))),
    h('span', { class: 'sr' }, `von ${total}`));
}

function renderDetail() {
  clear(detail);
  const r = results[kind];
  if (!r || r.error) return;
  const label = KINDS.find((k) => k.value === kind).label;
  const rows = r.rows.filter((x) => !filterArt || x.art === filterArt);
  const filt = seg([{ value: '', label: 'alle' }, ...CATS.filter((c) => c.key !== 'offiziell' && c.key !== 'leer').map((c) => ({ value: c.key, label: c.label }))], filterArt, (v) => { filterArt = v; renderDetail(); }, 'Art filtern');
  detail.append(
    h('div', { class: 'field-row' }, h('h2', { class: 'section-title' }, `Abweichungen bei ${label}`), h('span', { class: 'muted tnum' }, num(rows.length)), h('span', { class: 'spacer' }), filt),
    rows.length ? h('div', { class: 'scroll table-scroll' }, h('table', { class: 'grid-table sticky' },
      h('thead', null, h('tr', null, h('th', null, 'Index'), h('th', null, 'ROM-Name'), h('th', null, 'Art'), h('th', null, 'Offizieller Name'))),
      h('tbody', null, rows.map((x) => h('tr', null,
        h('td', { class: 'mono tnum muted' }, String(x.index).padStart(3, '0')),
        h('td', { class: 'mono' }, x.rom || h('span', { class: 'muted' }, '(leer)')),
        h('td', null, h('span', { class: 'badge ' + ({ abgekuerzt: 'b-blue', englisch: 'b-amber', fremd: 'b-red' }[x.art] || 'b-grey') }, CATS.find((c) => c.key === x.art)?.label || x.art)),
        h('td', { class: 'mono' }, x.offiziell || h('span', { class: 'muted' }, '–')))))))
      : emptyNote('Keine Abweichungen', 'Alle Namen dieser Art stimmen mit den offiziellen überein.'));
}
