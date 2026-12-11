// Werkstatt: the team's translation work. Progress, texts with source and context, checks, glossary.
// Everything here is also /api/werkstatt/* (docs/WERKSTATT.md), so scripts and AI agents can do the same.
import { api, h, clear, icon, toast, fail, num, seg, emptyNote, loading, profileHint, debounce, go, state, on, imgUrl, baseName, modal } from './core.js';
import { openTextEditor } from './texteditor.js';

const N = 60;
const STATUS = { offen: ['offen', 'b-grey'], bestaetigt: ['bestätigt', 'b-mint'], verbessert: ['verbessert', 'b-mint'],
  veraltet: ['bestätigt, seitdem geändert', 'b-amber'], ki: ['von KI bestätigt', 'b-blue'] };
const CHECK_SHORT = { geteilt: 'geteilt', breite: 'zu breit', platzhalter: 'Platzhalter', unuebersetzt: 'unübersetzt', glossar: 'Glossar', einheitlich: 'uneinheitlich' };

let root, body, hintBox, tabSeg, expertBox, tab = 'uebersicht', st = null, q = '', ab = 0, sel = null, checkSel = '', checkAb = 0, ctl = null;
const expert = () => localStorage.getItem('gw.expert') === '1';
const who = () => localStorage.getItem('gw.wer') || '';

export function mount(el) {
  root = el;
  expertBox = h('input', { type: 'checkbox', checked: expert(), onchange: () => { localStorage.setItem('gw.expert', expertBox.checked ? '1' : '0'); render(); } });
  tabSeg = seg([{ value: 'uebersicht', label: 'Übersicht' }, { value: 'texte', label: 'Texte' }, { value: 'pruefungen', label: 'Prüfungen' }, { value: 'glossar', label: 'Glossar' }],
    tab, (v) => { tab = v; render(); }, 'Bereich');
  hintBox = h('div');
  body = h('div', { class: 'ws-body' });
  root.append(h('div', { class: 'page' },
    h('div', { class: 'viewbar' }, h('h1', { class: 'view-title' }, 'Werkstatt'), tabSeg, h('span', { class: 'spacer' }),
      h('label', { class: 'check', title: 'Zeigt den Spieltext mit \\n, \\l, \\p und Codes statt lesbarer Absätze' },
        h('span', { class: 'switch' }, expertBox, h('span', { class: 'switch-ui' })), 'Steuerzeichen zeigen'),
      h('a', { class: 'btn', href: '#', onclick: (e) => { e.preventDefault(); location.href = imgUrl('werkstatt/export'); }, title: 'Alle Texte mit Quelle, Status und Kontext als JSON-Zeilen' }, icon('export'), 'Export')),
    hintBox, body));
  on('rom-changed', () => { st = null; sel = null; q = ''; ab = 0; });
  on('context-changed', () => { if (!root.hidden) load(); });
}

export function show(params) {
  if (params.get('tab')) { tab = params.get('tab'); tabSeg.set(tab); }
  if (params.has('q')) { q = params.get('q') || ''; ab = 0; }
  if (params.get('adr')) sel = params.get('adr');
  load();
}

async function load() {
  clear(hintBox);
  if (!state.status?.profile) {
    hintBox.append(profileHint('Die Werkstatt speichert Status, Kontext und Glossar im Hack-Profil dieser ROM.'));
    clear(body);
    return;
  }
  if (!st) clear(body).append(loading('Lese alle Texte, ordne sie Karten zu und vergleiche mit der Quelle …'));
  try {
    st = await api('werkstatt/status');
    render();
  } catch (e) { clear(body).append(emptyNote('Werkstatt nicht bereit', e.message)); }
}

function render() {
  if (!st) return;
  clear(body);
  if (tab === 'texte') return renderTexts();
  if (tab === 'pruefungen') return renderChecks();
  if (tab === 'glossar') return renderGlossary();
  renderOverview();
}

/* ------------------------------------------------------------------ Übersicht */
function pct(a, b) { return b ? Math.round((a / b) * 1000) / 10 : 0; }
function bar(part, total, cls = '') {
  return h('span', { class: 'ws-bar ' + cls, title: `${num(part)} von ${num(total)}` }, h('span', { style: { width: pct(part, total) + '%' } }));
}

function renderOverview() {
  const g = st.statistik.gesamt;
  const src = st.quelle || {};
  const langSel = h('select', { class: 'input', 'aria-label': 'Quelle' },
    h('option', { value: '' }, 'keine Quelle'),
    st.sprachprofile.map((l) => h('option', { value: l.crc32, selected: l.crc32 === src.crc32 }, `${(l.sprache || '?').toUpperCase()} ${l.linie || ''} · ${baseName(l.rom)}`)));
  const langIn = h('input', { class: 'input input-xs', value: src.sprache || 'en', 'aria-label': 'Quellsprache', size: 4, title: 'Sprachkürzel der Quelle, z. B. en' });
  const setSource = async (b) => {
    try { await api('werkstatt/quelle', b); st = null; await load(); toast('Quelle gesetzt'); } catch (e) { fail(e); }
  };
  langSel.addEventListener('change', () => setSource(langSel.value ? { crc32: langSel.value, sprache: langIn.value } : {}));
  const pick = async () => {
    try {
      const r = await api('dialog', { kind: 'rom' });
      if (r.path) await setSource({ pfad: r.path, sprache: langIn.value || 'en' });
    } catch (e) { fail(e); }
  };
  body.append(h('section', { class: 'panel ws-source' },
    h('div', { class: 'field-row' }, h('strong', null, 'Quelle'), langSel, h('span', { class: 'muted' }, 'Sprache'), langIn,
      h('button', { type: 'button', class: 'btn btn-sm', onclick: pick }, icon('folder'), 'Quell-ROM wählen …')),
    src.fehler ? h('p', { class: 'hint hint-warn' }, icon('warn'), src.fehler)
      : h('p', { class: 'panel-meta' }, src.crc32
        ? `Jeder Text wird mit derselben Zeigerstelle in der Quell-ROM verglichen. ${num(g.mit_quelle)} von ${num(g.texte)} Texten haben eine Quelle.`
        : 'Ohne Quelle zählt die Werkstatt nur Prüfstand und Kontext. Mit einer ROM in der Quellsprache (meist das englische Original) kommen Vergleich, Übersetzungsstand und die Prüfungen gegen die Quelle dazu.')));

  const stat = (n, label, hint, cls = '') => h('div', { class: 'ws-stat ' + cls }, h('span', { class: 'bignum' }, num(n)), h('span', { class: 'ws-stat-label' }, label), hint ? h('span', { class: 'muted small' }, hint) : null);
  body.append(h('section', { class: 'ws-stats' },
    stat(g.texte, 'Texte', `${num(st.statistik.karten.length)} Karten`),
    stat(g.uebersetzt, 'übersetzt', st.statistik.quelle_geladen ? `${pct(g.uebersetzt, g.mit_quelle)} % der Texte mit Quelle` : 'braucht eine Quelle'),
    stat(g.geprueft, 'von Menschen geprüft', `${num(g.bestaetigt)} bestätigt · ${num(g.verbessert)} verbessert`, 'ok'),
    stat(g.offen, 'offen', g.veraltet ? `davon ${num(g.veraltet)} seit der Bestätigung geändert` : 'Ansehen allein zählt nicht'),
    g.ki ? stat(g.ki, 'von KI bestätigt', 'zählt nicht als geprüft', 'ki') : null),
  h('div', { class: 'ws-total' }, bar(g.geprueft, g.texte, 'big'), h('span', { class: 'tnum' }, `${pct(g.geprueft, g.texte)} % geprüft`)));

  const maps = st.statistik.karten;
  const rows = maps.map((m) => h('tr', null,
    h('td', null, h('button', { type: 'button', class: 'linkish', onclick: () => go('werkstatt', { tab: 'texte', q: `karte:${m.karte}` }) }, m.name || m.karte), ' ', h('span', { class: 'muted mono small' }, m.karte)),
    h('td', { class: 'r tnum' }, num(m.texte)),
    h('td', { class: 'r tnum' }, st.statistik.quelle_geladen ? num(m.uebersetzt) : '–'),
    h('td', { class: 'r tnum' }, num(m.geprueft)),
    h('td', { class: 'r tnum' }, num(m.offen)),
    h('td', { class: 'ws-barcell' }, bar(m.geprueft, m.texte)),
    h('td', { class: 'actions' }, h('button', { type: 'button', class: 'chip' + (m.kontext ? ' chip-strong' : ''), onclick: () => editMapContext(m) }, icon('edit'), m.kontext ? 'Kontext' : 'Kontext …'))));
  body.append(h('section', { class: 'ws-maps' },
    h('div', { class: 'field-row' }, h('h2', { class: 'section-title' }, 'Fortschritt je Karte'),
      h('span', { class: 'muted small' }, `wenigste geprüft zuerst · ${num(st.statistik.ohne_karte)} Texte ohne Karte (Menüs, Tabellen, Kampf)`)),
    maps.length ? h('div', { class: 'scroll ws-tablewrap' }, h('table', { class: 'grid-table sticky' },
      h('thead', null, h('tr', null, h('th', null, 'Karte'), h('th', { class: 'r' }, 'Texte'), h('th', { class: 'r' }, 'übersetzt'), h('th', { class: 'r' }, 'geprüft'), h('th', { class: 'r' }, 'offen'), h('th', null, 'Stand'), h('th', null, ''))),
      h('tbody', null, rows)))
      : emptyNote('Keine Karten gefunden', 'Diese ROM hat keine Kartentabelle an einer bekannten Stelle; die Texte stehen trotzdem unter „Texte“.')));
}

/* ------------------------------------------------------------------ context form */
function contextForm(felder, inherited = {}, onSave) {
  const inputs = {};
  const grid = h('div', { class: 'ws-ctx' }, Object.entries(st.felder).map(([k, label]) => {
    const multi = k === 'kontext' || k === 'lore';
    const inp = h(multi ? 'textarea' : 'input', { class: 'input', rows: multi ? 2 : undefined, value: felder[k] || '', placeholder: inherited[k] ? `von der Karte: ${inherited[k]}` : '', 'aria-label': label });
    inputs[k] = inp;
    return h('label', { class: 'field' + (multi ? ' span-all' : '') }, h('span', { class: 'field-label' }, label), inp);
  }));
  const save = h('button', { type: 'button', class: 'btn btn-sm btn-primary', onclick: async () => {
    const out = {};
    for (const [k, inp] of Object.entries(inputs)) out[k] = inp.value;
    try { await onSave(out); toast('Kontext gespeichert'); } catch (e) { fail(e); }
  } }, icon('disk'), 'Kontext speichern');
  return h('div', { class: 'form-grid' }, grid, h('div', { class: 'panel-actions' }, save,
    h('span', { class: 'muted small' }, 'Hilft Menschen und KI beim Schreiben: wer spricht, wo, in welcher Stimmung, wie alt.')));
}

function editMapContext(m) {
  const form = contextForm(m.kontext_felder || {}, {}, async (felder) => {
    await api('werkstatt/kontext', { karte: m.karte, felder });
    dlg.close('saved');
    st = await api('werkstatt/status');
    render();
  });
  const dlg = modal({ title: `Kontext der Karte ${m.name || m.karte}`, body: h('div', null,
    h('p', { class: 'panel-meta' }, 'Gilt für alle Texte dieser Karte, solange ein Text kein eigenes Feld hat.'), form), actions: [] });
  api('werkstatt/karten').then((d) => {
    const cur = d.karten.find((x) => x.karte === m.karte);
    if (cur) for (const [k, v] of Object.entries(cur.kontext_felder || {})) { const inp = form.querySelector(`[aria-label="${st.felder[k]}"]`); if (inp && !inp.value) inp.value = v; }
  }).catch(() => {});
}

/* ------------------------------------------------------------------ Texte */
function renderTexts() {
  const input = h('input', { type: 'search', class: 'input', value: q, placeholder: 'Suchen: Wörter, Adresse, karte:3.1 sprecher:oma status:offen pruefung:glossar', 'aria-label': 'Texte suchen' });
  const run = debounce(() => { q = input.value.trim(); ab = 0; loadTexts(); }, 250);
  input.addEventListener('input', run);
  const quick = (label, val) => h('button', { type: 'button', class: 'chip', onclick: () => { input.value = val; q = val; ab = 0; loadTexts(); } }, label);
  const list = h('ul', { class: 'rows ws-list', 'aria-label': 'Texte' });
  const meta = h('p', { class: 'panel-meta' });
  const pager = h('div', { class: 'pager pager-inline' });
  const detail = h('div', { class: 'ws-detail' });
  body.append(h('div', { class: 'split ws-split' },
    h('div', { class: 'split-list' }, h('div', { class: 'field-row' }, input),
      h('div', { class: 'chips' }, quick('offen', 'status:offen'), quick('geprüft', 'status:geprueft'), quick('geändert seit Bestätigung', 'status:veraltet'),
        quick('mit Befund', 'pruefung:breite'), quick('ohne Kontext', 'kontext:nein')),
      meta, h('div', { class: 'scroll' }, list), pager),
    detail));
  body._list = list; body._meta = meta; body._pager = pager; body._detail = detail;
  loadTexts();
  if (sel) loadDetail(sel);
  else detail.append(emptyNote('Text wählen', 'Links einen Text anklicken. Hier stehen dann Quelle, Kontext, Befunde und die Knöpfe zum Bestätigen und Bearbeiten.'));
}

async function loadTexts() {
  const list = body._list;
  if (!list) return;
  if (ctl) ctl.abort();
  ctl = new AbortController();
  clear(list).append(h('li', null, loading(q ? `Suche „${q}“ …` : 'Lese Texte …')));
  try {
    const p = new URLSearchParams({ q, ab: String(ab), n: String(N), experte: expert() ? '1' : '0' });
    const d = await api('werkstatt/texte?' + p.toString(), undefined, { signal: ctl.signal });
    clear(list);
    body._meta.textContent = q ? `${num(d.treffer)} Treffer in ${num(d.gesamt)} Texten` : `${num(d.gesamt)} Texte`;
    if (!d.zeilen.length) list.append(h('li', null, emptyNote('Nichts gefunden', 'Filter: karte:, sprecher:, status:, quelle:, text:, adr:, pruefung:, kontext:ja/nein')));
    for (const r of d.zeilen) {
      const [label, cls] = STATUS[r.status] || [r.status, 'b-grey'];
      list.append(h('li', null, h('button', { type: 'button', class: 'row-btn ws-row' + (r.adr === sel ? ' on' : ''), onclick: (e) => { sel = r.adr; for (const b of list.querySelectorAll('.ws-row.on')) b.classList.remove('on'); e.currentTarget.classList.add('on'); loadDetail(r.adr); } },
        h('span', { class: 'ws-row-head' }, h('span', { class: 'mono small' }, r.adr), h('span', { class: 'badge ' + cls }, label),
          r.karte ? h('span', { class: 'muted small ws-ell' }, r.karte) : null,
          r.befunde.map((b) => h('span', { class: 'badge b-amber' }, CHECK_SHORT[b] || b))),
        h('span', { class: 'ws-row-text' }, (r.text || '').split('\n')[0]))));
    }
    const pages = Math.ceil(d.treffer / N), page = Math.floor(ab / N) + 1;
    clear(body._pager);
    if (pages > 1) body._pager.append(
      h('button', { type: 'button', class: 'btn btn-sm', disabled: page <= 1, onclick: () => { ab -= N; loadTexts(); } }, '‹'),
      h('span', { class: 'tnum' }, `${num(page)} / ${num(pages)}`),
      h('button', { type: 'button', class: 'btn btn-sm', disabled: page >= pages, onclick: () => { ab += N; loadTexts(); } }, '›'));
  } catch (e) {
    if (e.name === 'AbortError') return;
    clear(list).append(h('li', null, emptyNote('Suche nicht möglich', e.message)));
  }
}

async function loadDetail(adr) {
  const box = body._detail;
  if (!box) return;
  clear(box).append(loading());
  let d;
  try { d = await api('werkstatt/text/' + adr); } catch (e) { clear(box).append(emptyNote('Text nicht lesbar', e.message)); return; }
  const ex = expert();
  const [label, cls] = STATUS[d.status] || [d.status, 'b-grey'];
  const whoIn = h('input', { class: 'input input-xs', value: who(), placeholder: 'Name', 'aria-label': 'Wer bestätigt', size: 10, onchange: (e) => localStorage.setItem('gw.wer', e.target.value) });
  const refresh = async () => { await loadDetail(adr); loadTexts(); st = await api('werkstatt/status'); };
  const confirmBtn = h('button', { type: 'button', class: 'btn btn-sm btn-primary', onclick: async () => {
    try { await api('werkstatt/bestaetigen', { adressen: [d.adr], wer: whoIn.value }); toast('Bestätigt'); await refresh(); } catch (e) { fail(e); }
  } }, icon('check'), d.status === 'bestaetigt' ? 'Erneut bestätigen' : 'Passt so: bestätigen');
  const reopen = d.status === 'bestaetigt' || d.status === 'veraltet' || d.status === 'ki'
    ? h('button', { type: 'button', class: 'btn btn-sm btn-ghost', onclick: async () => { try { await api('werkstatt/oeffnen', { adr: d.adr }); await refresh(); } catch (e) { fail(e); } } }, icon('undo'), 'Zurücknehmen') : null;
  const editBtn = h('button', { type: 'button', class: 'btn btn-sm', onclick: () => openTextEditor({ adr: d.adr, onDone: refresh }) }, icon('edit'), 'Bearbeiten');
  const pr = d.pruefung;
  const findings = d.befunde.map((f) => {
    const key = f.pruefung === 'glossar' && f.begriffe?.length === 1 ? `glossar:${f.begriffe[0].begriff}` : f.pruefung;
    return h('li', { class: 'ws-finding' }, h('span', { class: 'badge b-amber' }, CHECK_SHORT[f.pruefung] || f.pruefung), h('span', null, f.detail),
      h('button', { type: 'button', class: 'chip', title: 'Dieser Befund ist hier Absicht; die Prüfung schweigt für diesen Text', onclick: async () => {
        try { await api('werkstatt/gewollt', { adr: d.adr, pruefung: key }); await refresh(); } catch (e) { fail(e); }
      } }, 'gewollt'));
  });
  const group = d.einheitlich ? h('section', { class: 'ws-group' },
    h('h3', { class: 'section-title' }, 'Gleiche Quelle, andere Übersetzung'), h('p', { class: 'panel-meta' }, d.einheitlich.grund),
    h('ul', { class: 'rows' }, d.einheitlich.varianten.map((v) => h('li', { class: 'ws-variant' + (v.adressen.includes(d.adr) ? ' mine' : '') },
      h('span', { class: 'tnum muted small' }, v.anzahl === 1 ? '1 Stelle' : `${v.anzahl} Stellen`),
      d.einheitlich.vorschlag === v.adr ? h('span', { class: 'badge b-mint' }, 'Vorschlag') : null,
      h('span', { class: 'ws-pre' }, v.text),
      v.adressen.includes(d.adr) ? h('span', { class: 'muted small' }, 'diese Fassung') : h('button', { type: 'button', class: 'chip', onclick: async () => {
        try { await api('edit', { table: 'texts', adr: d.adr, raw: v.raw }); toast('Fassung übernommen'); await refresh(); } catch (e) { fail(e); }
      } }, 'übernehmen'))))) : null;
  clear(box).append(h('div', { class: 'ws-detail-in' },
    h('div', { class: 'field-row' }, h('span', { class: 'mono' }, d.adr), h('span', { class: 'badge ' + cls }, label),
      d.wer || d.zeit ? h('span', { class: 'muted small' }, [d.wer, d.zeit].filter(Boolean).join(' · ')) : null,
      h('span', { class: 'spacer' }), d.karte ? h('button', { type: 'button', class: 'chip', onclick: () => go('welt', { karte: d.karte_id }) }, icon('map'), d.karte) : null),
    d.wo ? h('p', { class: 'panel-meta' }, `${d.wo}${d.sicher ? '' : ' (vermutlich)'}`) : (!d.skript ? h('p', { class: 'panel-meta' }, 'Kein Skript zeigt diesen Text direkt: Menü, Tabelle oder Kampftext.') : null),
    h('div', { class: 'ws-texts' },
      h('div', null, h('span', { class: 'field-label' }, 'Übersetzung'), h('p', { class: 'ws-pre ws-cur' }, ex ? d.raw : d.text)),
      d.quelle !== null ? h('div', null, h('span', { class: 'field-label' }, 'Quelle'), h('p', { class: 'ws-pre ws-src' }, ex ? d.quelle_raw : d.quelle)) : null),
    h('p', { class: 'panel-meta' + (pr.zu_breit.length || pr.nicht_darstellbar.length ? ' c-warn' : '') },
      pr.nicht_darstellbar.length ? `nicht darstellbar: ${pr.nicht_darstellbar.join(' ')}` : `${pr.zeilen.length} Zeilen, breiteste ${Math.max(0, ...pr.zeilen)} px · ${pr.bytes} Bytes`),
    h('div', { class: 'panel-actions' }, confirmBtn, whoIn, editBtn, reopen),
    findings.length ? h('section', null, h('h3', { class: 'section-title' }, 'Befunde'), h('ul', { class: 'rows' }, findings)) : null,
    group,
    h('section', null, h('h3', { class: 'section-title' }, 'Kontext'),
      d.kontext.von_karte.length ? h('p', { class: 'panel-meta' }, `Von der Karte übernommen: ${d.kontext.von_karte.map((k) => st.felder[k]).join(', ')}`) : null,
      contextForm(Object.fromEntries(Object.entries(d.kontext.felder).filter(([k]) => !d.kontext.von_karte.includes(k))), d.karte_kontext,
        async (felder) => { await api('werkstatt/kontext', { adr: d.adr, felder }); await refresh(); }))));
}

/* ------------------------------------------------------------------ Prüfungen */
async function renderChecks() {
  body.append(loading('Prüfe alle Texte …'));
  let d;
  try { d = await api('werkstatt/pruefungen' + (checkSel ? `?nur=${checkSel}&ab=${checkAb}&n=${N}&experte=${expert() ? 1 : 0}` : '')); }
  catch (e) { clear(body).append(emptyNote('Prüfungen nicht möglich', e.message)); return; }
  clear(body);
  const cards = Object.entries(d.namen).map(([k, text]) => h('button', { type: 'button', class: 'ws-check' + (k === checkSel ? ' on' : ''), onclick: () => { checkSel = k; checkAb = 0; render(); } },
    h('span', { class: 'bignum' }, num(d.zaehler[k] ?? 0)), h('span', { class: 'ws-stat-label' }, CHECK_SHORT[k]), h('span', { class: 'muted small' }, text)));
  body.append(h('section', { class: 'ws-checks' }, cards));
  if (!d.quelle) body.append(h('p', { class: 'hint hint-info' }, icon('text'), 'Platzhalter, unübersetzt, Glossar und uneinheitlich brauchen eine Quelle: unter Übersicht wählen.'));
  if (!checkSel) { body.append(emptyNote('Prüfung wählen', 'Oben eine Prüfung anklicken, dann stehen hier ihre Befunde. „gewollt“ bei einem Text lässt die Prüfung dort schweigen.')); return; }
  const items = d.befunde || [];
  const list = h('ul', { class: 'rows ws-findings' }, items.map((f) => h('li', { class: 'ws-finding-row' },
    h('div', { class: 'field-row' }, h('button', { type: 'button', class: 'linkish mono', onclick: () => go('werkstatt', { tab: 'texte', q: f.adr, adr: f.adr }) }, f.adr),
      f.karte ? h('span', { class: 'muted small' }, f.karte) : null, h('span', { class: 'ws-ell' }, f.detail)),
    checkSel === 'einheitlich'
      ? h('ul', { class: 'rows' }, f.varianten.map((v) => h('li', { class: 'ws-variant' }, h('span', { class: 'tnum muted small' }, `${v.anzahl}×`),
        f.vorschlag === v.adr ? h('span', { class: 'badge b-mint' }, 'Vorschlag') : null, h('span', { class: 'ws-pre' }, v.text))))
      : h('div', { class: 'ws-texts' }, h('p', { class: 'ws-pre ws-cur' }, f.text), f.quelle !== null && f.quelle !== undefined ? h('p', { class: 'ws-pre ws-src' }, f.quelle) : null,
        f.anderer ? h('p', { class: 'ws-pre ws-src' }, f.anderer) : null))));
  const total = d.zaehler[checkSel] || 0, pages = Math.ceil(total / N), page = Math.floor(checkAb / N) + 1;
  body.append(h('div', { class: 'scroll ws-findwrap' }, items.length ? list : emptyNote('Keine Befunde', 'Diese Prüfung findet nichts.')),
    pages > 1 ? h('div', { class: 'pager pager-inline' },
      h('button', { type: 'button', class: 'btn btn-sm', disabled: page <= 1, onclick: () => { checkAb -= N; render(); } }, '‹'),
      h('span', { class: 'tnum' }, `${num(page)} / ${num(pages)}`),
      h('button', { type: 'button', class: 'btn btn-sm', disabled: page >= pages, onclick: () => { checkAb += N; render(); } }, '›')) : null);
}

/* ------------------------------------------------------------------ Glossar */
async function renderGlossary() {
  body.append(loading());
  let d;
  try { d = await api('werkstatt/glossar'); } catch (e) { clear(body).append(emptyNote('Glossar nicht lesbar', e.message)); return; }
  clear(body);
  const tbody = h('tbody');
  const addRow = (t = {}) => tbody.append(h('tr', null,
    h('td', null, h('input', { class: 'input', value: t.quelle || '', 'aria-label': 'Quelle' })),
    h('td', null, h('input', { class: 'input', value: t.ziel || '', 'aria-label': 'Übersetzung' })),
    h('td', null, h('input', { class: 'input', value: t.notiz || '', 'aria-label': 'Notiz' })),
    h('td', { class: 'actions' }, h('button', { type: 'button', class: 'btn btn-icon btn-ghost', 'aria-label': 'Zeile entfernen', onclick: (e) => e.currentTarget.closest('tr').remove() }, icon('close')))));
  d.team.forEach(addRow);
  if (!d.team.length) addRow();
  const save = async () => {
    const begriffe = [...tbody.querySelectorAll('tr')].map((tr) => { const [a, b, c] = tr.querySelectorAll('input'); return { quelle: a.value, ziel: b.value, notiz: c.value }; }).filter((t) => t.quelle.trim() && t.ziel.trim());
    try { const r = await api('werkstatt/glossar', { begriffe }); toast(`${r.begriffe.length} Begriffe gespeichert`); render(); } catch (e) { fail(e); }
  };
  const official = Object.values(d.pokeapi || {}).some(Boolean);
  body.append(h('section', { class: 'panel' },
    h('p', { class: 'panel-meta' }, `${num(d.aktiv)} Begriffe aktiv. ` + (official
      ? 'Dazu kommen die offiziellen Namen aus PokéAPI (Pokémon, Attacken, Items, Fähigkeiten). Ein Team-Begriff gewinnt gegen den offiziellen Namen.'
      : 'Offizielle Namen aus PokéAPI kommen dazu, sobald sie unter Prüfen geladen sind.')),
    h('div', { class: 'scroll' }, h('table', { class: 'grid-table' },
      h('thead', null, h('tr', null, h('th', null, 'Quelle'), h('th', null, 'Übersetzung'), h('th', null, 'Notiz'), h('th', null, ''))), tbody)),
    h('div', { class: 'panel-actions' },
      h('button', { type: 'button', class: 'btn btn-sm', onclick: () => addRow() }, icon('plus'), 'Begriff'),
      h('button', { type: 'button', class: 'btn btn-sm btn-primary', onclick: save }, icon('disk'), 'Glossar speichern'))));
}
