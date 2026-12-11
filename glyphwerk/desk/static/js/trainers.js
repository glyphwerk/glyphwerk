// Trainer: the trainer table with teams, search, class filter and spelling hints.
import { api, h, $, clear, toast, state, on, num, hex, emptyNote, loading, debounce, imgUrl } from './core.js';

let root, body, search, classSel, onlyFlags, meta, data = null, flags = new Map(), shown = 250, ver = 0;

// sprites come from the ROM itself (trainer and Pokemon picture tables, found by shape)
const pic = (kind, i, cls, alt) => h('img', { class: cls, src: imgUrl(`${kind}/pic/${i}`, { v: ver }), alt, loading: 'lazy', decoding: 'async',
  onerror: (ev) => { ev.target.style.display = 'none'; } });

export function mount(el) {
  root = el;
  search = h('input', { class: 'input', type: 'search', placeholder: 'Name, Klasse, Pokémon oder Nr. …', 'aria-label': 'Trainer suchen', oninput: debounce(() => { shown = 250; render(); }, 120) });
  classSel = h('select', { class: 'input', 'aria-label': 'Klasse', onchange: () => { shown = 250; render(); } });
  onlyFlags = h('input', { type: 'checkbox', onchange: () => { shown = 250; render(); } });
  meta = h('div', { class: 'countbar' });
  body = h('div', { class: 'scroll table-scroll' });
  root.append(h('div', { class: 'page' },
    h('div', { class: 'viewbar' }, h('h1', { class: 'view-title' }, 'Trainer'), search, classSel,
      h('label', { class: 'check' }, onlyFlags, 'nur Auffällige'), h('span', { class: 'spacer' })),
    meta, body));
  on('rom-changed', () => { data = null; });
}

export async function show(params) {
  if (params.get('q')) search.value = params.get('q');
  if (data) { render(); return; }
  clear(body).append(loading('Lese Trainertabelle …'));
  try {
    data = await api('trainers');
    ver = Date.now();
    state.trainers = data.rows;
    computeFlags();
    const classes = [...new Set(data.rows.map((r) => r.class_name))].sort((a, b) => a.localeCompare(b, 'de', { numeric: true }));
    clear(classSel).append(h('option', { value: '' }, 'Alle Klassen'), classes.map((c) => h('option', { value: c }, c)));
    render();
  } catch (e) { clear(body).append(emptyNote('Trainertabelle nicht lesbar', e.message)); }
}

function lev(a, b, max) {
  if (Math.abs(a.length - b.length) > max) return max + 1;
  const prev = new Array(b.length + 1), cur = new Array(b.length + 1);
  for (let j = 0; j <= b.length; j++) prev[j] = j;
  for (let i = 1; i <= a.length; i++) {
    cur[0] = i;
    let best = cur[0];
    for (let j = 1; j <= b.length; j++) {
      cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      if (cur[j] < best) best = cur[j];
    }
    if (best > max) return max + 1;
    for (let j = 0; j <= b.length; j++) prev[j] = cur[j];
  }
  return prev[b.length];
}

function computeFlags() {
  flags = new Map();
  const add = (id, f) => { if (!flags.has(id)) flags.set(id, []); flags.get(id).push(f); };
  const byClass = new Map();
  for (const r of data.rows) {
    if (r.id > 0 && !r.name.trim()) add(r.id, { kind: 'leer', text: 'leerer Name' });
    if (!byClass.has(r.class)) byClass.set(r.class, new Map());
    const m = byClass.get(r.class);
    if (r.name.trim()) { if (!m.has(r.name)) m.set(r.name, []); m.get(r.name).push(r.id); }
  }
  for (const m of byClass.values()) {
    const names = [...m.keys()].filter((n) => n.length >= 3);
    for (let i = 0; i < names.length; i++) {
      for (let j = i + 1; j < names.length; j++) {
        const a = names[i], b = names[j];
        const max = Math.min(a.length, b.length) < 6 ? 1 : 2;
        const d = lev(a, b, max);
        if (d >= 1 && d <= max) {
          for (const id of m.get(a)) add(id, { kind: 'spell', text: 'Schreibweise prüfen', other: b });
          for (const id of m.get(b)) add(id, { kind: 'spell', text: 'Schreibweise prüfen', other: a });
        }
      }
    }
  }
}

function render() {
  const q = search.value.trim().toLowerCase();
  const cls = classSel.value;
  const rows = data.rows.filter((r) => (!cls || r.class_name === cls) && (!onlyFlags.checked || flags.has(r.id)) &&
    (!q || r.name.toLowerCase().includes(q) || String(r.class_name).toLowerCase().includes(q) || String(r.id) === q || r.team.some((t) => t.name.toLowerCase().includes(q)) || (r.orte || []).some((o) => o.karte.toLowerCase().includes(q))));
  const nFlag = [...flags.values()].length;
  const nEmpty = [...flags.values()].filter((f) => f.some((x) => x.kind === 'leer')).length;
  clear(meta).append(
    h('span', null, h('strong', { class: 'tnum' }, num(data.table.count ?? data.rows.length)), ' Trainer'),
    data.table.offset !== undefined ? h('span', { class: 'mono muted' }, 'Tabelle ' + hex(data.table.offset, 7)) : null,
    h('span', null, h('strong', { class: 'tnum' }, num(rows.length)), ' angezeigt'),
    h('span', { class: nFlag ? 'warn-text' : 'muted' }, h('strong', { class: 'tnum' }, num(nFlag)), ' auffällig'),
    nEmpty ? h('span', { class: 'muted' }, num(nEmpty) + ' ohne Namen') : null);
  if (!data.table.ok) { clear(body).append(emptyNote('Keine Trainertabelle', data.table.why || '')); return; }
  const tb = h('tbody');
  for (const r of rows.slice(0, shown)) {
    const f = flags.get(r.id) || [];
    const cls = String(r.class_name ?? '');
    tb.append(h('tr', { class: f.length ? 'flagged' : '' },
      h('td', { class: 'mono tnum muted' }, String(r.id).padStart(3, '0')),
      h('td', { class: 'tr-pic-cell' }, pic('trainers', r.pic, 'tr-pic', 'Bild ' + r.pic)),
      h('td', { class: 'tr-name' }, r.name.trim() ? r.name : h('span', { class: 'muted' }, '(leer)'),
        r.double ? h('span', { class: 'badge b-blue tr-double', title: 'Doppelkampf' }, 'Doppel') : null),
      h('td', { class: 'tr-class' }, /^\d*$/.test(cls) ? h('span', { class: 'muted' }, 'Klasse ' + (cls || r.class)) : cls),
      h('td', { class: 'tr-place' }, (r.orte || []).length ? h('span', { title: r.orte.map((o) => o.karte + ' · ' + o.wo).join(' / ') }, r.orte[0].karte.replace(/ \(\d+\.\d+\)$/, ''), r.orte.length > 1 ? h('span', { class: 'muted' }, ' +' + (r.orte.length - 1)) : null) : h('span', { class: 'muted' }, '–')),
      h('td', { class: 'c' }, h('span', { class: 'sex ' + (r.female ? 'w' : 'm'), title: r.female ? 'weiblich' : 'männlich' }, r.female ? 'w' : 'm')),
      h('td', { class: 'tr-hints' }, f.map((x) => h('span', { class: 'badge ' + (x.kind === 'leer' ? 'b-red' : 'b-amber'), title: x.other ? `ähnlich: „${x.other}“` : '' }, x.text + (x.other ? ' · ' + x.other : '')))),
      h('td', null, h('div', { class: 'team' }, r.team.map((t) => h('span', { class: 'mon' }, pic('mons', t.species, 'mon-pic', ''), h('span', null, t.name), h('span', { class: 'lvl mono tnum' }, t.level)))))));
  }
  const tableEl = h('table', { class: 'grid-table sticky trainers' },
    h('colgroup', null, h('col', { style: { width: '52px' } }), h('col', { style: { width: '56px' } }), h('col', { style: { width: '190px' } }), h('col', { style: { width: '170px' } }), h('col', { style: { width: '160px' } }), h('col', { style: { width: '48px' } }), h('col', { style: { width: '230px' } }), h('col')),
    h('thead', null, h('tr', null, h('th', null, 'Nr.'), h('th', null, h('span', { class: 'sr-only' }, 'Bild')), h('th', null, 'Name'), h('th', null, 'Klasse'), h('th', null, 'Ort'), h('th', { class: 'c' }, 'w/m'), h('th', null, 'Hinweise'), h('th', null, 'Team'))),
    tb);
  clear(body).append(tableEl);
  if (!rows.length) body.append(emptyNote('Kein Trainer passt', 'Suche oder Filter ändern.'));
  if (rows.length > shown) body.append(h('div', { class: 'more' }, h('button', { type: 'button', class: 'btn btn-sm', onclick: () => { shown += 500; render(); } }, `${num(rows.length - shown)} weitere anzeigen`)));
}
