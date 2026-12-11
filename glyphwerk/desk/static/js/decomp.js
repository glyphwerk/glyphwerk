// Decomp: open a pokeemerald / pokeemerald-expansion / pokefirered folder and read items, trainers, maps and texts
// from the source files. "Bauen" runs make in the project folder, only after a confirmation. "Engine" shows the
// engine profile (CFRU) of the ROM that is open in the studio.
import { api, h, clear, num, emptyNote, loading, debounce, seg, toast, fail, confirmDialog, imgUrl, go, icon, state } from './core.js';

let root, head, body, tabs, sum = null, tab = 'uebersicht', poll = null;
const cache = {};

const TABS = [
  { value: 'uebersicht', label: 'Übersicht' }, { value: 'texte', label: 'Texte' }, { value: 'karten', label: 'Karten' },
  { value: 'trainer', label: 'Trainer' }, { value: 'items', label: 'Items' }, { value: 'bauen', label: 'Bauen' },
  { value: 'engine', label: 'Engine der ROM' },
];

export function mount(el) {
  root = el;
  head = h('div', { class: 'viewbar' });
  tabs = seg(TABS, tab, (v) => { tab = v; render(); }, 'Decomp-Bereiche');
  body = h('div', { class: 'scroll', style: { overflow: 'auto', padding: '14px 20px', height: 'calc(100vh - 150px)' } });
  root.append(h('div', { class: 'page' }, head, h('div', { style: { padding: '8px 20px 0' } }, tabs), body));
}

export async function show(params) {
  if (params.get('tab') && TABS.some((t) => t.value === params.get('tab'))) { tab = params.get('tab'); tabs.set(tab); }
  try {
    const st = await api('decomp/status');
    sum = st.projekt;
    renderHead(st);
  } catch (e) { clear(body).append(emptyNote('Decomp-Status nicht lesbar', e.message)); return; }
  render(params);
}

export function hide() { if (poll) { clearInterval(poll); poll = null; } }

function renderHead(st) {
  const open = h('button', { type: 'button', class: 'btn', onclick: pickFolder }, icon('folder'), sum ? 'Anderen Ordner' : 'Decomp-Ordner öffnen');
  const reload = sum ? h('button', { type: 'button', class: 'btn', title: 'Dateien neu einlesen (nach Änderungen im Editor)',
    onclick: async () => { try { sum = await api('decomp/reload', null); for (const k in cache) delete cache[k]; toast('Neu eingelesen'); render(); } catch (e) { fail(e); } } }, icon('refresh'), 'Neu einlesen') : null;
  clear(head).append(h('h1', { class: 'view-title' }, 'Decomp'),
    sum ? h('span', { class: 'chip chip-static' }, sum.name, h('span', { class: 'muted' }, ' · ' + sum.art_name + (sum.branch ? ' · ' + sum.branch : ''))) : null,
    h('span', { class: 'spacer' }), reload, open);
  if (!sum && st.zuletzt && st.zuletzt.length) {
    head.append(h('span', { class: 'muted small' }, 'Zuletzt: '), st.zuletzt.slice(0, 3).map((p) =>
      h('button', { type: 'button', class: 'btn btn-xs', title: p, onclick: () => openFolder(p) }, p.split(/[\\/]/).pop())));
  }
}

async function pickFolder() {
  try {
    const r = await api('dialog', { kind: 'ordner', start: sum ? sum.ordner : '' });
    if (r.path) await openFolder(r.path);
  } catch (e) { fail(e); }
}

async function openFolder(path) {
  clear(body).append(loading('Lese ' + path + ' …'));
  try {
    sum = await api('decomp/open', { folder: path });
    for (const k in cache) delete cache[k];
    toast(`${sum.name}: ${sum.art_name}`);
    show(new URLSearchParams());
  } catch (e) { fail(e); clear(body).append(emptyNote('Ordner nicht geöffnet', e.message)); }
}

async function get(key, path) {
  if (!cache[key]) cache[key] = await api(path);
  return cache[key];
}

function render(params = new URLSearchParams()) {
  if (poll && tab !== 'bauen') { clearInterval(poll); poll = null; }
  if (tab === 'engine') return renderEngine();
  if (!sum) {
    clear(body).append(emptyNote('Kein Decomp-Projekt offen',
      'Einen Ordner von pokeemerald, pokeemerald-expansion oder pokefirered öffnen. Gelesen wird aus den Quelldateien; '
      + 'nichts im Ordner wird verändert. Gebaut wird nur auf Knopfdruck unter „Bauen“.',
      h('button', { type: 'button', class: 'btn btn-primary', onclick: pickFolder }, icon('folder'), 'Ordner wählen')));
    return;
  }
  ({ uebersicht: renderSummary, texte: renderTexts, karten: renderMaps, trainer: renderTrainers, items: renderItems, bauen: renderBuild })[tab](params);
}

const table = (head, rows) => rows.length ? h('table', { class: 'grid-table compact' },
  h('thead', null, h('tr', null, head.map((x) => h('th', null, x)))), h('tbody', null, rows)) : h('p', { class: 'muted small' }, 'keine');

const shown = (t) => (t || '').replace(/\\n/g, '\n').replace(/\\l/g, '\n').replace(/\\p/g, ' ¶\n');

// width cell: red = overflows whatever the buffers hold, amber = only with a long name or number
function pxCell(t) {
  const color = t.zu_breit ? 'var(--red, #f87171)' : (t.knapp ? 'var(--amber, #f5b14c)' : (t.textfenster ? '' : 'var(--tx3, #8a8f98)'));
  const title = t.px === null ? 'nicht messbar: ' + t.unbekannt.join(' ')
    : (t.px_ohne_puffer !== t.px ? `${t.px_ohne_puffer} px ohne Namen und Zahlen, ${t.px} px mit den längsten` : `${t.px} px`)
      + (!t.textfenster ? ' · nur im C-Code genutzt: eigenes Fenster, nicht gegen das Textfenster geprüft'
        : (sum && sum.texte.messung ? ` · Textfenster ${sum.texte.messung.fenster_px} px` : ''));
  return h('td', { class: 'tnum mono', style: { color }, title }, t.px === null ? '?' : String(t.px));
}

/* ------------------------------------------------------------------ summary */
function renderSummary() {
  const s = sum;
  const card = (title, n, note) => h('div', { class: 'panel', style: { border: '1px solid var(--line)', borderRadius: '8px', minWidth: '0' } },
    h('div', { class: 'label' }, title), h('div', { style: { fontSize: '28px', fontWeight: '600' }, class: 'tnum' }, num(n)), note ? h('div', { class: 'muted small' }, note) : null);
  clear(body).append(
    h('p', { class: 'muted small' }, s.ordner),
    h('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(11em, 1fr))', gap: '12px', margin: '10px 0 18px' } },
      card('Texte', s.texte.anzahl, `${num(s.texte.mit_sprecher)} mit Sprecher · ${num(s.texte.zu_breit)} zu breit · ${num(s.texte.knapp)} knapp`),
      card('Karten', s.karten.anzahl, s.karten.fehler.length ? `${s.karten.fehler.length} nicht lesbar` : 'alle lesbar'),
      card('Trainer', s.trainer.anzahl, s.trainer.quelle || s.trainer.grund),
      card('Items', s.items.anzahl, s.items.quelle || s.items.grund)),
    h('h3', { class: 'block-head' }, 'Erkannt an'), h('ul', null, s.belege.map((b) => h('li', { class: 'mono small' }, b))),
    s.texte.messung ? h('p', { class: 'small' }, 'Zeilenbreite gemessen mit ', h('span', { class: 'mono' }, s.texte.messung.zeichen || 'Glyphwerk-Zeichentabelle'),
      ' und ', h('span', { class: 'mono' }, s.texte.messung.breiten), `, Textfenster ${s.texte.messung.fenster_px} px.`,
      s.texte.nicht_messbar ? ` ${num(s.texte.nicht_messbar)} Texte enthalten Zeichen ohne Eintrag und sind nicht gemessen.` : '') : null,
    s.karten.fehler.length ? [h('h3', { class: 'block-head' }, 'Nicht lesbar'), h('ul', null, s.karten.fehler.map((f) => h('li', { class: 'mono small' }, f)))] : null,
    h('h3', { class: 'block-head' }, 'Texte weitergeben'),
    h('p', { class: 'small' }, 'Alle Texte mit Quelle (Datei:Zeile), Karte, Sprecher und Zeilenbreite als JSON Lines, für die Werkstatt oder andere Werkzeuge.'),
    h('a', { class: 'btn', href: imgUrl('decomp/export'), download: 'decomp_texte.jsonl' }, icon('export'), 'Texte exportieren'));
}

/* ------------------------------------------------------------------ texts */
let tq = '', tnur = '', tkarte = '';
async function renderTexts(params) {
  if (params && params.get('karte')) tkarte = params.get('karte');
  const input = h('input', { class: 'input', type: 'search', placeholder: 'Text oder Label …', value: tq, 'aria-label': 'Texte durchsuchen',
    oninput: debounce(() => { tq = input.value; list(); }, 200) });
  const filt = seg([{ value: '', label: 'alle' }, { value: 'zu_breit', label: 'zu breit', title: 'läuft über, egal welcher Name oder welche Zahl eingesetzt wird' },
    { value: 'knapp', label: 'knapp', title: 'läuft nur mit langem Namen oder großer Zahl über' },
    { value: 'ohne_sprecher', label: 'ohne Sprecher' }, { value: 'nicht_messbar', label: 'nicht messbar' }], tnur, (v) => { tnur = v; list(); }, 'Filter');
  const out = h('div');
  clear(body).append(h('div', { style: { display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap', marginBottom: '10px' } }, input, filt,
    tkarte ? h('button', { type: 'button', class: 'chip', onclick: () => { tkarte = ''; renderTexts(); } }, 'Karte ' + tkarte, icon('close')) : null), out);
  const list = async () => {
    clear(out).append(loading('Suche …'));
    let r;
    try { r = await api('decomp/texts?' + new URLSearchParams({ q: tq, nur: tnur, karte: tkarte, n: '300' })); } catch (e) { clear(out).append(emptyNote('Texte nicht lesbar', e.message)); return; }
    clear(out).append(h('div', { class: 'countbar' }, h('span', null, h('strong', { class: 'tnum' }, num(r.hits)), ` von ${num(r.total)} Texten`), r.hits > r.rows.length ? h('span', { class: 'muted' }, `erste ${r.rows.length} gezeigt`) : null),
      table(['Label', 'Text', 'Karte', 'Sprecher', 'px'], r.rows.map((t) => h('tr', null,
        h('td', { class: 'mono small', title: `${t.datei}:${t.zeile}` }, t.label),
        h('td', { style: { whiteSpace: 'pre-wrap', minWidth: '18em' } }, shown(t.text)),
        h('td', null, t.map ? h('a', { href: '#decomp?tab=karten&karte=' + encodeURIComponent(t.map) }, t.map) : h('span', { class: 'muted' }, t.art)),
        h('td', { class: 'small' }, t.sprecher.length ? t.sprecher.map((s) => h('div', null, `${s.art} ${s.nr}`, s.gfx ? h('span', { class: 'muted' }, ' · ' + s.gfx.replace('OBJ_EVENT_GFX_', '')) : null)) : h('span', { class: 'muted' }, '–')),
        pxCell(t)))));
  };
  list();
}

/* ------------------------------------------------------------------ maps */
async function renderMaps(params) {
  const left = h('div', { style: { overflow: 'auto', borderRight: '1px solid var(--line)', maxHeight: 'calc(100vh - 190px)' } });
  const right = h('div', { style: { overflow: 'auto', padding: '0 18px', maxHeight: 'calc(100vh - 190px)', minWidth: '0' } });
  clear(body).append(h('div', { style: { display: 'grid', gridTemplateColumns: 'minmax(0, 260px) minmax(0, 1fr)', gap: '0' } }, left, right));
  let d;
  try { d = await get('maps', 'decomp/maps'); } catch (e) { clear(left).append(emptyNote('Karten nicht lesbar', e.message)); return; }
  for (const m of d.maps) {
    left.append(h('button', { type: 'button', class: 'list-row', style: { display: 'flex', width: '100%', justifyContent: 'space-between', padding: '5px 10px', background: 'transparent', border: '0', color: 'inherit', cursor: 'pointer', textAlign: 'left' },
      onclick: () => openMap(m.folder, right) }, h('span', null, m.folder), h('span', { class: 'muted small tnum' }, m.group === null ? '–' : `${m.group}.${m.num}`)));
  }
  const want = params && params.get('karte');
  if (want) openMap(want, right);
  else if (d.maps.length) openMap(d.maps[0].folder, right);
}

async function openMap(folder, right) {
  clear(right).append(loading('Lese ' + folder + ' …'));
  let m;
  try { m = await api('decomp/maps/' + encodeURIComponent(folder)); } catch (e) { clear(right).append(emptyNote('Karte nicht lesbar', e.message)); return; }
  clear(right).append(
    h('div', { class: 'detail-title' }, h('div', { class: 'label mono' }, m.id + ' · ' + m.layout), h('h2', null, m.name)),
    h('p', { class: 'muted small' }, `${m.mapsec} · ${m.music} · ${m.weather || ''}`),
    h('h3', { class: 'block-head' }, `Figuren (${m.objects.length})`),
    table(['Nr.', 'Grafik', 'Stelle', 'Skript', 'Flag'], m.objects.map((o) => h('tr', null, h('td', { class: 'tnum' }, String(o.nr)),
      h('td', { class: 'mono small' }, (o.graphics_id || '').replace('OBJ_EVENT_GFX_', '')), h('td', { class: 'mono' }, `${o.x},${o.y}`),
      h('td', { class: 'mono small' }, o.script || '–'), h('td', { class: 'mono small muted' }, o.flag || '–')))),
    h('h3', { class: 'block-head' }, `Warps (${m.warps.length})`),
    table(['Stelle', 'Ziel'], m.warps.map((w) => h('tr', null, h('td', { class: 'mono' }, `${w.x},${w.y}`), h('td', { class: 'mono small' }, `${w.dest_map} · ${w.dest_warp_id}`)))),
    h('h3', { class: 'block-head' }, `Schilder, Items, Auslöser (${m.bgs.length + m.coords.length})`),
    table(['Art', 'Stelle', 'Inhalt'], [...m.bgs, ...m.coords].map((b) => h('tr', null, h('td', null, b.type || ''), h('td', { class: 'mono' }, `${b.x},${b.y}`),
      h('td', { class: 'mono small' }, b.script || b.item || b.var || '–')))),
    h('h3', { class: 'block-head' }, `Texte auf dieser Karte (${m.texte.length})`),
    table(['Label', 'Text', 'Sprecher', 'px'], m.texte.map((t) => h('tr', null, h('td', { class: 'mono small' }, t.label),
      h('td', { style: { whiteSpace: 'pre-wrap' } }, shown(t.text)),
      h('td', { class: 'small' }, t.sprecher.map((s) => `${s.art} ${s.nr}` + (s.gfx ? ' · ' + s.gfx.replace('OBJ_EVENT_GFX_', '') : '')).join(', ') || '–'),
      pxCell(t)))));
}

/* ------------------------------------------------------------------ trainers, items */
async function renderTrainers() {
  clear(body).append(loading('Lese Trainer …'));
  let d;
  try { d = await get('trainers', 'decomp/trainers'); } catch (e) { clear(body).append(emptyNote('Trainer nicht lesbar', e.message)); return; }
  if (!d.quelle) { clear(body).append(emptyNote('Keine Trainerdaten', d.grund)); return; }
  clear(body).append(h('p', { class: 'muted small' }, `${num(d.rows.length)} Trainer aus ${d.quelle}`),
    table(['ID', 'Name', 'Klasse', 'Doppel', 'Team', 'Items'], d.rows.map((t) => h('tr', null,
      h('td', { class: 'mono small', title: `${t.datei}:${t.zeile}` }, t.id), h('td', null, t.name || '–'), h('td', { class: 'small' }, t.klasse),
      h('td', null, t.doppel ? 'ja' : ''),
      h('td', { class: 'small' }, t.mons.map((m) => h('div', null, (m.nickname ? m.nickname + ' · ' : '') + m.species.replace('SPECIES_', ''), m.level !== null ? h('span', { class: 'muted' }, ' Lv ' + m.level) : null, m.item ? h('span', { class: 'muted' }, ' @ ' + m.item.replace('ITEM_', '')) : null))),
      h('td', { class: 'small' }, t.items.map((x) => x.replace('ITEM_', '')).join(', '))))));
}

async function renderItems() {
  clear(body).append(loading('Lese Items …'));
  let d;
  try { d = await get('items', 'decomp/items'); } catch (e) { clear(body).append(emptyNote('Items nicht lesbar', e.message)); return; }
  if (!d.quelle) { clear(body).append(emptyNote('Keine Itemdaten', d.grund)); return; }
  clear(body).append(h('p', { class: 'muted small' }, `${num(d.rows.length)} Items aus ${d.quelle}`),
    table(['Nr.', 'ID', 'Name', 'Preis', 'Tasche', 'Beschreibung'], d.rows.map((r) => h('tr', null,
      h('td', { class: 'tnum' }, String(r.index)), h('td', { class: 'mono small', title: r.zeile ? `${r.datei}:${r.zeile}` : r.datei }, r.id),
      h('td', null, r.name || h('span', { class: 'muted mono small' }, r.name_quelle)),
      h('td', { class: 'tnum' }, r.price !== null ? num(r.price) : h('span', { class: 'mono small muted', title: 'Ausdruck im Quelltext' }, r.price_ausdruck)),
      h('td', { class: 'small' }, (r.pocket || '').replace('POCKET_', '')),
      h('td', { style: { whiteSpace: 'pre-wrap' }, class: 'small' }, shown(r.description))))));
}

/* ------------------------------------------------------------------ build */
async function renderBuild() {
  const target = h('input', { class: 'input mono', placeholder: 'Ziel (leer = Standard, z. B. modern)', style: { width: '16em' }, 'aria-label': 'make-Ziel' });
  const jobs = h('input', { class: 'input mono', type: 'number', min: '1', max: '64', placeholder: '-j', style: { width: '5em' }, 'aria-label': 'Parallele Jobs' });
  const log = h('pre', { class: 'mono small', style: { background: 'var(--bg2, #0e1115)', border: '1px solid var(--line)', padding: '10px', maxHeight: '55vh', overflow: 'auto', whiteSpace: 'pre-wrap' } });
  const info = h('div', { class: 'small' });
  const start = h('button', { type: 'button', class: 'btn btn-primary', onclick: async () => {
    const ok = await confirmDialog({ title: 'Projekt bauen?', ok: 'make starten',
      text: `Startet make${target.value ? ' ' + target.value : ''}${jobs.value ? ' -j' + jobs.value : ''} im Ordner ${sum.ordner}. Das führt das Makefile des Projekts aus.` });
    if (!ok) return;
    try { await api('decomp/build', { bestaetigt: true, ziel: target.value.trim(), jobs: Number(jobs.value || 0) }); watch(); } catch (e) { fail(e); }
  } }, icon('play'), 'Bauen');
  const stop = h('button', { type: 'button', class: 'btn', onclick: async () => { try { await api('decomp/build/stop', null); } catch (e) { fail(e); } } }, icon('stop'), 'Abbrechen');
  clear(body).append(
    h('p', { class: 'small' }, sum.make ? ['make: ', h('span', { class: 'mono' }, sum.make)] : h('span', { style: { color: 'var(--red, #f87171)' } }, 'make nicht gefunden. MSYS2 oder WSL einrichten oder GLYPHWERK_MAKE auf make.exe setzen.')),
    h('div', { style: { display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap', margin: '8px 0 12px' } }, target, jobs, start, stop), info, log);
  const show1 = (s) => {
    if (!s || !s.befehl) { clear(info).append(h('span', { class: 'muted' }, 'Noch kein Bau in dieser Sitzung.')); return; }
    clear(info).append(h('span', { class: 'mono' }, s.befehl), ' · ', s.laeuft ? 'läuft' : (s.gestoppt ? 'abgebrochen' : (s.rueckgabe === 0 ? 'fertig' : 'Fehler ' + s.rueckgabe)), ` · ${s.sekunden} s`,
      (s.roms || []).map((p) => h('button', { type: 'button', class: 'btn btn-xs', style: { marginLeft: '8px' },
        onclick: async () => { try { await api('rom/open', { path: p }); go('spielen'); } catch (e) { fail(e); } } }, 'Im Studio öffnen: ' + p.split(/[\\/]/).pop())));
    log.textContent = (s.log || []).join('\n');
    log.scrollTop = log.scrollHeight;
  };
  const watch = () => {
    if (poll) clearInterval(poll);
    const tick = async () => {
      try { const s = await api('decomp/build'); show1(s); if (!s.laeuft && poll) { clearInterval(poll); poll = null; } } catch (e) { clearInterval(poll); poll = null; }
    };
    poll = setInterval(tick, 1000);
    tick();
  };
  try { show1(await api('decomp/build')); } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ engine of the open ROM */
async function renderEngine() {
  if (!state.status || !state.status.rom) { clear(body).append(emptyNote('Keine ROM offen', 'Das Engine-Profil gilt für die ROM, die im Studio offen ist.')); return; }
  clear(body).append(loading('Prüfe die ROM …'));
  let e;
  try { e = await api('engine'); } catch (err) { clear(body).append(emptyNote('Engine nicht bestimmbar', err.message)); return; }
  if (!e.engine) { clear(body).append(emptyNote('Keine bekannte Engine', (e.evidence || []).join(' · '))); return; }
  const p = e.profil;
  clear(body).append(h('h2', null, p.name), h('p', { class: 'muted small' }, 'Quelle: ' + p.quelle),
    h('h3', { class: 'block-head' }, `Belege (Wert ${e.score})`), h('ul', null, e.evidence.map((x) => h('li', { class: 'small' }, x))),
    h('h3', { class: 'block-head' }, 'Tabellen dieser ROM'),
    table(['Tabelle', 'Adresse', 'umgezogen', 'Stellen einig'], Object.entries(e.tabellen).map(([k, v]) => h('tr', null, h('td', { class: 'mono small' }, k),
      h('td', { class: 'mono' }, v.offset || '–'), h('td', null, v.umgezogen ? 'ja' : ''), h('td', null, v.einig ? 'ja' : h('span', { style: { color: 'var(--red, #f87171)' } }, 'nein'))))),
    h('h3', { class: 'block-head' }, 'Spielstand'), h('p', { class: 'small mono' }, `Signatur ${p.speicher.signatur_standard} oder eigene (${Object.keys(p.speicher.bekannte_signaturen).join(', ')}) · Sektordaten ${p.speicher.sektordaten} · Flags ${p.speicher.flags} · Variablen ${p.speicher.variablen}`),
    h('h3', { class: 'block-head' }, 'Engine-Flags (CFRU-Standard, ein Hack kann sie umlegen)'),
    table(['Flag', 'Name', 'Bedeutung'], Object.entries(p.flags).map(([k, v]) => h('tr', null, h('td', { class: 'mono' }, k), h('td', { class: 'mono small' }, v.name), h('td', { class: 'small' }, v.bedeutung)))),
    h('h3', { class: 'block-head' }, 'Engine-Variablen'),
    table(['Variable', 'Name', 'Bedeutung'], Object.entries(p.variablen).map(([k, v]) => h('tr', null, h('td', { class: 'mono' }, k), h('td', { class: 'mono small' }, v.name), h('td', { class: 'small' }, v.bedeutung)))),
    h('h3', { class: 'block-head' }, 'Eigene Textgruppen der Engine'), h('p', { class: 'small mono' }, p.texte.join(' · ')));
}
