// Welt: every map of the ROM with its events (people, warps, signs, hidden items, trigger fields).
// The plan shows the map size with markers; warps jump to their target map.
import { api, h, clear, num, emptyNote, loading, debounce, on, go } from './core.js';

let root, list, detail, search, data = null, itemNames = [], current = null;

const KIND = {
  obj: { color: '#5eead4', label: 'Figur' },
  warp: { color: '#93c5fd', label: 'Tür/Warp' },
  sign: { color: '#fcd34d', label: 'Schild' },
  hidden: { color: '#f9a8d4', label: 'verstecktes Item' },
  coord: { color: '#c4b5fd', label: 'Auslöser' },
};

export function mount(el) {
  root = el;
  search = h('input', { class: 'input', type: 'search', placeholder: 'Ort oder Gruppe.Nr …', 'aria-label': 'Karte suchen', oninput: debounce(renderList, 120) });
  list = h('div', { class: 'scroll world-list', style: { overflow: 'auto', borderRight: '1px solid var(--line, #2a2f36)' } });
  detail = h('div', { class: 'scroll world-detail', style: { overflow: 'auto', padding: '16px 20px' } });
  root.append(h('div', { class: 'page' },
    h('div', { class: 'viewbar' }, h('h1', { class: 'view-title' }, 'Welt'), search, h('span', { class: 'spacer' })),
    h('div', { style: { display: 'grid', gridTemplateColumns: '300px 1fr', minHeight: '0', flex: '1', height: 'calc(100vh - 120px)' } }, list, detail)));
  on('rom-changed', () => { data = null; current = null; });
}

export async function show(params) {
  if (!data) {
    clear(list).append(loading('Lese Karten …'));
    try {
      data = await api('maps');
      itemNames = (await api('names?kind=items')).names || [];
    } catch (e) { clear(list).append(emptyNote('Karten nicht lesbar', e.message)); return; }
  }
  if (!data.ok) { clear(list).append(emptyNote('Keine Kartentabelle gefunden', data.reason || '')); return; }
  renderList();
  const want = params.get('karte');
  if (want) openMap(want);
  else if (!current && data.maps.length) openMap(`${data.maps[0].group}.${data.maps[0].num}`);
}

function renderList() {
  if (!data || !data.ok) return;
  const q = search.value.trim().toLowerCase();
  const rows = data.maps.filter((m) => !q || m.label.toLowerCase().includes(q));
  const byName = new Map();
  for (const m of rows) {
    const k = m.name || 'ohne Ortsnamen';
    if (!byName.has(k)) byName.set(k, []);
    byName.get(k).push(m);
  }
  clear(list).append(h('div', { class: 'countbar', style: { padding: '8px 12px' } },
    h('span', null, h('strong', { class: 'tnum' }, num(rows.length)), ' Karten'),
    h('span', { class: 'mono muted' }, 'Tabelle ' + data.tabelle)));
  for (const [name, ms] of byName) {
    list.append(h('div', { class: 'label', style: { padding: '10px 12px 4px', opacity: 0.8 } }, name, h('span', { class: 'muted' }, ' ' + ms.length)));
    for (const m of ms) {
      const id = `${m.group}.${m.num}`;
      list.append(h('button', {
        type: 'button', class: 'list-row' + (current === id ? ' active' : ''), 'data-id': id,
        style: { display: 'flex', width: '100%', justifyContent: 'space-between', padding: '5px 12px', background: current === id ? 'var(--sel, #1f2a2a)' : 'transparent', border: '0', color: 'inherit', cursor: 'pointer', textAlign: 'left' },
        onclick: () => openMap(id),
      }, h('span', { class: 'mono' }, id, m.extra ? h('span', { class: 'badge b-grey', style: { marginLeft: '6px' }, title: 'Aus einer Gruppentabelle, die die Haupttabelle nicht nennt. Die Nummer vergibt das Studio; das Spiel nutzt eine eigene.' }, 'Zusatz') : null),
        h('span', { class: 'muted small tnum' }, `${m.width}×${m.height} · ${m.objects} Fig.`)));
    }
  }
}

async function openMap(id) {
  current = id;
  for (const b of list.querySelectorAll('.list-row')) {
    const on = b.dataset.id === id;
    b.classList.toggle('active', on);
    b.style.background = on ? 'var(--sel, #1f2a2a)' : 'transparent';
  }
  clear(detail).append(loading('Lese Karte ' + id + ' …'));
  let m;
  try { m = await api('maps/' + id); } catch (e) { clear(detail).append(emptyNote('Karte nicht lesbar', e.message)); return; }
  const marks = [];
  for (const o of m.objects_list) marks.push({ x: o.x, y: o.y, k: 'obj', t: `Figur ${o.id}` + (o.trainer_id ? ` · Trainer ${o.trainer_id}` : '') });
  for (const w of m.warps_list) marks.push({ x: w.x, y: w.y, k: 'warp', t: `Warp nach ${w.ziel_gruppe}.${w.ziel_karte}`, go: `${w.ziel_gruppe}.${w.ziel_karte}` });
  for (const s of m.signs_list) marks.push({ x: s.x, y: s.y, k: s.art === 7 ? 'hidden' : 'sign', t: s.art === 7 ? `versteckt: ${itemNames[s.item] || 'Item ' + s.item}` : 'Schild' });
  for (const c of m.coords_list) marks.push({ x: c.x, y: c.y, k: 'coord', t: `Auslöser (Var ${c.var.toString(16).toUpperCase()} = ${c.wert})` });
  const cell = Math.max(4, Math.min(14, Math.floor(640 / Math.max(m.width, m.height))));
  const cv = h('canvas', { width: String(m.width * cell), height: String(m.height * cell), style: { imageRendering: 'pixelated', background: '#14181d', border: '1px solid #2a2f36', cursor: 'crosshair', maxWidth: '100%' } });
  const tip = h('div', { class: 'muted small', style: { minHeight: '1.4em', marginTop: '6px' } }, 'Auf eine Markierung zeigen; Warps per Klick öffnen.');
  const ctx = cv.getContext('2d');
  ctx.strokeStyle = 'rgba(255,255,255,0.04)';
  for (let x = 0; x <= m.width; x++) { ctx.beginPath(); ctx.moveTo(x * cell + 0.5, 0); ctx.lineTo(x * cell + 0.5, m.height * cell); ctx.stroke(); }
  for (let y = 0; y <= m.height; y++) { ctx.beginPath(); ctx.moveTo(0, y * cell + 0.5); ctx.lineTo(m.width * cell, y * cell + 0.5); ctx.stroke(); }
  for (const mk of marks) {
    ctx.fillStyle = KIND[mk.k].color;
    ctx.fillRect(mk.x * cell + 1, mk.y * cell + 1, cell - 2, cell - 2);
  }
  const at = (ev) => {
    const r = cv.getBoundingClientRect();
    const x = Math.floor((ev.clientX - r.left) / r.width * m.width), y = Math.floor((ev.clientY - r.top) / r.height * m.height);
    return { x, y, hits: marks.filter((mk) => mk.x === x && mk.y === y) };
  };
  cv.addEventListener('mousemove', (ev) => { const p = at(ev); tip.textContent = `(${p.x},${p.y}) ` + (p.hits.map((x) => x.t).join(' · ') || ''); });
  cv.addEventListener('click', (ev) => { const w = at(ev).hits.find((x) => x.go); if (w) go('welt', { karte: w.go }); });
  const legend = h('div', { style: { display: 'flex', gap: '14px', flexWrap: 'wrap', margin: '8px 0 14px' } },
    Object.values(KIND).map((k) => h('span', { class: 'small' }, h('span', { style: { display: 'inline-block', width: '10px', height: '10px', background: k.color, marginRight: '6px', borderRadius: '2px' } }), k.label)));
  const table = (head, rows) => rows.length ? h('table', { class: 'grid-table compact', style: { marginBottom: '18px' } },
    h('thead', null, h('tr', null, head.map((x) => h('th', null, x)))), h('tbody', null, rows)) : h('p', { class: 'muted small' }, 'keine');
  clear(detail).append(
    h('div', { class: 'detail-title' }, h('div', { class: 'label' }, `Karte ${id} · Kopf ${m.header}`), h('h2', null, m.name || 'ohne Ortsnamen')),
    h('p', { class: 'muted small' }, `${m.width} × ${m.height} Felder · Ort-ID ${m.mapsec} · Musik ${m.music} · ${m.map_scripts.length} Kartenskripte`),
    m.extra ? h('p', { class: 'muted small' }, 'Zusatzkarte: Die Haupttabelle nennt sie nicht. Die Nummer vergibt das Studio; welche Nummer das Spiel nutzt, zeigt die Spur beim Spielen.') : null,
    cv, tip, legend,
    h('h3', { class: 'block-head' }, `Figuren (${m.objects_list.length})`),
    table(['Nr.', 'Grafik', 'Stelle', 'Trainer', 'Skript', 'Flag'], m.objects_list.map((o) => h('tr', null,
      h('td', { class: 'mono tnum' }, String(o.id)), h('td', { class: 'mono tnum' }, String(o.gfx)), h('td', { class: 'mono' }, `${o.x},${o.y}`),
      h('td', null, o.trainer_id ? h('a', { href: '#trainer?q=' + o.trainer_id }, 'Nr. ' + o.trainer_id) : (o.trainer ? h('span', { class: 'muted' }, 'Sicht ' + o.sicht) : '–')),
      h('td', null, o.script ? h('a', { class: 'mono', href: '#texte?q=' + o.script.toLowerCase(), title: 'Skriptadresse' }, o.script) : '–'),
      h('td', { class: 'mono muted' }, o.flag ? o.flag.toString(16).toUpperCase() : '–')))),
    h('h3', { class: 'block-head' }, `Warps (${m.warps_list.length})`),
    table(['Stelle', 'Ziel'], m.warps_list.map((w) => h('tr', null, h('td', { class: 'mono' }, `${w.x},${w.y}`),
      h('td', null, h('a', { href: `#welt?karte=${w.ziel_gruppe}.${w.ziel_karte}` }, `${w.ziel_gruppe}.${w.ziel_karte}`, h('span', { class: 'muted' }, ` · Warp ${w.ziel_warp}`)))))),
    h('h3', { class: 'block-head' }, `Schilder und versteckte Items (${m.signs_list.length})`),
    table(['Stelle', 'Art', 'Inhalt'], m.signs_list.map((s) => h('tr', null, h('td', { class: 'mono' }, `${s.x},${s.y}`),
      h('td', null, s.art === 7 ? 'verstecktes Item' : 'Schild'),
      h('td', null, s.art === 7 ? `${itemNames[s.item] || 'Item ' + s.item} ×${s.menge}` : h('span', { class: 'mono muted' }, s.script || '–'))))),
    h('h3', { class: 'block-head' }, `Auslöser-Felder (${m.coords_list.length})`),
    table(['Stelle', 'Variable', 'Wert', 'Skript'], m.coords_list.map((c) => h('tr', null, h('td', { class: 'mono' }, `${c.x},${c.y}`),
      h('td', { class: 'mono' }, c.var.toString(16).toUpperCase()), h('td', { class: 'mono tnum' }, String(c.wert)), h('td', { class: 'mono muted' }, c.script || '–')))));
}
