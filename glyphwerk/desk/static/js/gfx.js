// Grafik: every LZ77 block that decodes to whole 4bpp tiles, as a paged grid, with a detail inspector.
// Four more panes answer "is the graphics pass done?" with the same code as 'glyphwerk gfx':
// Inventur (inventory), Bildschirme (screens: preview and read-back), Am Bildschirm (on-screen,
// on the VRAM of the running game) and Vollständigkeit (completion).
import { api, h, $, $$, clear, icon, imgUrl, toast, fail, on, num, hex, emptyNote, loading, go, seg, modal } from './core.js';

const N = 120, CELL = 128;
let root, grid, pager, meta, detail, jump, ab = 0, total = 0, rows = [], sel = null, opts = { w: 16, pal: '', zoom: 3 };
const TABS = [
  { value: 'bloecke', label: 'Blöcke', title: 'Alle LZ77-Blöcke als Kacheln' },
  { value: 'inventur', label: 'Inventur', title: 'Gezählte Liste aller Grafiken, auf die die ROM zeigt' },
  { value: 'bildschirme', label: 'Bildschirme', title: 'Ganze Hintergründe: Vorschau und Text zurücklesen' },
  { value: 'live', label: 'Am Bildschirm', title: 'Welche Grafiken das laufende Spiel gerade zeigt' },
  { value: 'vollstaendigkeit', label: 'Vollständigkeit', title: 'Ein Urteil aus den Prüfberichten' },
];
let tabSeg, blockBar, panes = {}, tab = 'bloecke', inv = null, scr = null;

export function mount(el) {
  root = el;
  jump = h('input', { class: 'input mono', placeholder: 'Offset, z. B. 166DBC', 'aria-label': 'Zu Offset springen', maxlength: '8',
    onkeydown: (ev) => { if (ev.key === 'Enter') doJump(); } });
  meta = h('div', { class: 'panel-meta' });
  pager = h('div', { class: 'pager pager-inline' });
  grid = h('ul', { class: 'gfx-grid', 'aria-label': 'Grafiken' });
  detail = h('aside', { class: 'gfx-detail', 'aria-label': 'Grafik im Detail', hidden: true });
  tabSeg = seg(TABS, tab, (v) => go('grafik', v === 'bloecke' ? { ab: String(ab) } : { tab: v }), 'Grafik-Ansicht');
  blockBar = h('div', { class: 'gfx-blockbar' }, meta, h('span', { class: 'spacer' }),
    h('div', { class: 'field-row tight' }, jump, h('button', { type: 'button', class: 'btn', onclick: doJump }, 'Öffnen')), pager);
  panes = {
    bloecke: h('div', { class: 'gfx-body' }, h('div', { class: 'scroll gfx-scroll' }, grid), detail),
    inventur: h('div', { class: 'gfx-pane scroll', hidden: true }),
    bildschirme: h('div', { class: 'gfx-pane scroll', hidden: true }),
    live: h('div', { class: 'gfx-pane scroll', hidden: true }),
    vollstaendigkeit: h('div', { class: 'gfx-pane scroll', hidden: true }),
  };
  root.append(h('div', { class: 'page' },
    h('div', { class: 'viewbar' }, h('h1', { class: 'view-title' }, 'Grafik'), tabSeg, blockBar),
    ...Object.values(panes)));
  on('rom-changed', () => { rows = []; sel = null; detail.hidden = true; inv = null; scr = null; for (const k of Object.keys(panes)) panes[k].dataset.ready = ''; });
}

export function show(params) {
  setTab(TABS.some((t) => t.value === params.get('tab')) ? params.get('tab') : 'bloecke');
  if (tab !== 'bloecke') return;
  const nab = Number(params.get('ab') || 0);
  if (params.get('off')) openDetail({ offset: parseInt(params.get('off'), 16) });
  if (nab !== ab || !rows.length) { ab = nab; load(); }
}

function setTab(t) {
  tab = t;
  tabSeg.set(t);
  blockBar.hidden = t !== 'bloecke';
  for (const [k, el] of Object.entries(panes)) el.hidden = k !== t;
  const pane = panes[t];
  if (t === 'bloecke' || pane.dataset.ready) return;
  pane.dataset.ready = '1';
  ({ inventur: mountInventory, bildschirme: mountScreens, live: mountLive, vollstaendigkeit: mountCompletion })[t](pane);
}

async function doJump() {
  const raw = jump.value.trim().replace(/^0x/i, '');
  let v = parseInt(raw, 16);
  if (!Number.isFinite(v)) { toast('Offset als Hex angeben, z. B. 166DBC', 'err'); return; }
  if (raw.length === 8 && v >= 0x08000000) v -= 0x08000000;
  try {
    const d = await api(`gfx?off=${v.toString(16)}&n=${N}`);
    rows = d.rows || []; total = d.total || 0; ab = d.ab ?? 0;
    render();
    const hit = rows.find((r) => r.offset === v);
    openDetail(hit || { offset: v });
    if (!hit) toast(`Kein LZ77-Block genau bei ${hex(v, 7)}; die Liste steht beim nächsten danach.`, 'info');
    history.replaceState(null, '', '#grafik?ab=' + ab);
  } catch (e) { fail(e, 'Sprung'); }
}

async function load() {
  clear(grid).append(h('li', { class: 'gfx-loading' }, loading('Suche LZ77-Grafiken (beim ersten Mal einige Sekunden) …')));
  try {
    const d = await api(`gfx?ab=${ab}&n=${N}`);
    rows = d.rows || []; total = d.total || 0;
    render();
  } catch (e) { clear(grid).append(h('li', null, emptyNote('Grafiken nicht lesbar', e.message))); }
}

// A preview width that makes the block roughly square: 64 tiles -> 8 wide (a 64x64 sprite), 16 -> 4, 9 -> 3.
const autoWidth = (tiles) => Math.max(1, Math.min(16, Math.ceil(Math.sqrt(Math.min(tiles, 1024)))));

function previewDims(r, w) {
  const tw = Math.max(1, Math.min(w, r.tiles));
  const th = Math.ceil(Math.min(r.tiles, 1024) / tw);
  return [tw * 8, th * 8];
}

function render() {
  clear(grid);
  meta.textContent = `${num(total)} Blöcke · ${num(ab + 1)}–${num(Math.min(ab + N, total))}`;
  if (!rows.length) { grid.append(h('li', null, emptyNote('Keine Grafiken gefunden', ''))); }
  for (const r of rows) {
    const w = autoWidth(r.tiles);
    const [pw, ph] = previewDims(r, w);
    // integer scale that fills the cell; blocks bigger than the cell are shrunk to fit
    const s = Math.floor(Math.min(CELL / pw, CELL / ph));
    const f = s >= 1 ? s : Math.min(CELL / pw, CELL / ph);
    const im = h('img', { src: imgUrl('gfx/png/' + r.offset.toString(16), { w: String(w) }), alt: '', loading: 'lazy', decoding: 'async',
      width: String(Math.round(pw * f)), height: String(Math.round(ph * f)) });
    grid.append(h('li', null, h('button', { type: 'button', class: 'gfx-cell' + (sel && sel.offset === r.offset ? ' sel' : ''), dataset: { off: r.offset },
      'aria-label': `Grafik bei ${hex(r.offset, 7)}, ${r.tiles} Kacheln`, title: `${pw} × ${ph} px · ${s >= 1 ? s + '×' : 'verkleinert'}`, onclick: () => openDetail(r) },
    h('span', { class: 'gfx-thumb' }, im),
    h('span', { class: 'gfx-meta' }, h('span', { class: 'mono gfx-off' }, hex(r.offset, 7)), h('span', { class: 'gfx-tiles tnum' }, num(r.tiles) + ' Kacheln')))));
  }
  clear(pager);
  const pages = Math.ceil(total / N), page = Math.floor(ab / N) + 1;
  const goAb = (v) => go('grafik', { ab: String(Math.max(0, Math.min(v, Math.max(0, total - 1)))) });
  pager.append(
    h('button', { type: 'button', class: 'btn btn-sm btn-icon', 'aria-label': 'Vorige Seite', disabled: ab <= 0, onclick: () => goAb(ab - N) }, '‹'),
    h('span', { class: 'tnum' }, `${num(page)} / ${num(pages)}`),
    h('button', { type: 'button', class: 'btn btn-sm btn-icon', 'aria-label': 'Nächste Seite', disabled: ab + N >= total, onclick: () => goAb(ab + N) }, '›'));
  $('.gfx-scroll', root).scrollTop = 0;
}

function openDetail(r) {
  sel = r;
  for (const b of $$('.gfx-cell', grid)) b.classList.toggle('sel', Number(b.dataset.off) === r.offset);
  if (r.tiles) opts.w = autoWidth(r.tiles);
  renderDetail();
}

function renderDetail() {
  const r = sel;
  detail.hidden = false;
  clear(detail);
  const imgBox = h('div', { class: 'gfx-big' });
  const info = h('div', { class: 'mono muted gfx-dims' });
  const wOut = h('output', { class: 'mono tnum' }, String(opts.w));
  const zOut = h('output', { class: 'mono tnum' }, opts.zoom + '×');
  const pal = h('input', { class: 'input mono', placeholder: 'ohne = Graustufen', value: opts.pal, 'aria-label': 'Paletten-Offset (hex)', maxlength: '8',
    onkeydown: (ev) => { if (ev.key === 'Enter') { opts.pal = pal.value.trim().replace(/^0x/i, ''); draw(); } } });
  const wIn = h('input', { type: 'range', min: '1', max: '32', step: '1', value: String(opts.w), 'aria-label': 'Kacheln pro Zeile',
    oninput: () => { opts.w = Number(wIn.value); wOut.textContent = String(opts.w); }, onchange: () => draw() });
  const zIn = h('input', { type: 'range', min: '1', max: '8', step: '1', value: String(opts.zoom), 'aria-label': 'Zoom',
    oninput: () => { opts.zoom = Number(zIn.value); zOut.textContent = opts.zoom + '×'; applyZoom(); } });
  let cur = null;
  const applyZoom = () => { if (cur && cur.naturalWidth) { cur.style.width = cur.naturalWidth * opts.zoom + 'px'; cur.style.height = cur.naturalHeight * opts.zoom + 'px'; info.textContent = `${cur.naturalWidth} × ${cur.naturalHeight} px · ${opts.zoom}×`; } };
  const draw = () => {
    const p = { w: String(opts.w) };
    if (opts.pal) p.pal = opts.pal;
    const im = h('img', { class: 'pixel', alt: 'Grafik bei ' + hex(r.offset, 7), src: imgUrl('gfx/png/' + r.offset.toString(16), p) });
    im.addEventListener('load', () => { cur = im; applyZoom(); });
    im.addEventListener('error', () => { clear(imgBox).append(emptyNote('Nicht darstellbar', 'An diesem Offset liegt kein gültiger LZ77-Block oder die Palette ist ungültig.')); });
    clear(imgBox).append(im);
  };
  detail.append(
    h('div', { class: 'detail-headrow' },
      h('div', null, h('div', { class: 'label' }, 'Grafik'), h('h2', { class: 'mono' }, hex(r.offset, 7))),
      h('button', { type: 'button', class: 'btn btn-icon btn-ghost', 'aria-label': 'Detail schließen', onclick: () => { detail.hidden = true; sel = null; for (const b of $$('.gfx-cell', grid)) b.classList.remove('sel'); } }, icon('close'))),
    r.size ? h('dl', { class: 'kv kv-row' },
      h('dt', null, 'Größe'), h('dd', { class: 'mono tnum' }, num(r.size) + ' B'),
      h('dt', null, 'gepackt'), h('dd', { class: 'mono tnum' }, num(r.packed) + ' B'),
      h('dt', null, 'Kacheln'), h('dd', { class: 'mono tnum' }, num(r.tiles))) : null,
    h('div', { class: 'gfx-controls' },
      h('label', { class: 'ctl' }, h('span', { class: 'label' }, 'Breite'), wIn, wOut),
      h('label', { class: 'ctl' }, h('span', { class: 'label' }, 'Zoom'), zIn, zOut),
      h('div', { class: 'ctl' }, h('span', { class: 'label' }, 'Palette'), pal,
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => { opts.pal = pal.value.trim().replace(/^0x/i, ''); draw(); } }, 'Anwenden'))),
    h('div', { class: 'gfx-stage checker' }, imgBox), info);
  draw();
}

/* ------------------------------------------------------------ shared helpers of the three panes */
const size = (n) => (n < 10240 ? num(n) + ' B' : n < 10485760 ? num(Math.round(n / 1024)) + ' KiB' : num(Math.round(n / 104857.6) / 10) + ' MiB');
const fig = (value, label, title) => h('div', { class: 'gfx-fig', title: title || null },
  h('span', { class: 'gfx-fig-v tnum' }, value), h('span', { class: 'gfx-fig-l' }, label));
const lead = (text) => h('p', { class: 'gfx-lead' }, text);

function saveFile(name, text, type = 'application/json') {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = h('a', { href: url, download: name, hidden: true });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

async function readJsonFile(input, what) {
  const f = input.files && input.files[0];
  if (!f) return null;
  try { return JSON.parse(await f.text()); }
  catch { throw new Error(`${what}: ${f.name} ist kein gültiges JSON`); }
}

function fileField(id, label, hint) {
  const input = h('input', { type: 'file', id, accept: '.json,application/json', class: 'input' });
  return { input, row: h('div', { class: 'gfx-file' }, h('label', { class: 'label', for: id }, label), input,
    hint ? h('span', { class: 'muted gfx-hint' }, hint) : null) };
}

const offsetButton = (offset) => h('button', { type: 'button', class: 'btn btn-sm btn-ghost mono', title: 'Unter „Blöcke“ öffnen',
  onclick: () => go('grafik', { off: offset.toString(16) }) }, hex(offset, 7));

/* ------------------------------------------------------------ Inventur */
function mountInventory(pane) {
  const win = h('input', { id: 'gfx-inv-window', class: 'input mono', placeholder: 'leer = alle, z. B. 0x100:0x8000', maxlength: '24',
    onkeydown: (ev) => { if (ev.key === 'Enter') run(); } });
  const out = h('div', { class: 'gfx-out' });
  async function run() {
    const w = win.value.trim();
    clear(out).append(loading('Zähle Grafiken und Zeigerstellen (bei 32 MB einige Sekunden) …'));
    try {
      inv = await api('gfx/inventory' + (w ? '?window=' + encodeURIComponent(w) : ''));
      renderInventory(out, inv);
    } catch (e) { clear(out).append(emptyNote('Inventur nicht möglich', e.message)); }
  }
  clear(pane).append(h('div', { class: 'gfx-pane-inner' },
    lead('Jede komprimierte Grafik, auf die die ROM zeigt, gezählt. Erst gegen diese Liste lässt sich sagen, ob alle Grafiken mit Schrift übersetzt sind.'),
    h('div', { class: 'field-row gfx-row' }, h('label', { class: 'label', for: 'gfx-inv-window' }, 'Größenfenster'), win,
      h('button', { type: 'button', class: 'btn', onclick: run }, 'Neu zählen')),
    out));
  run();
}

function renderInventory(out, d) {
  const buckets = Object.entries(d.size_buckets || {});
  const w = d.window;
  clear(out).append(
    h('div', { class: 'gfx-figs' },
      fig(num(d.referenced_lz77_assets), 'Grafiken (LZ77)', 'Ströme, auf die mindestens ein Zeiger zeigt'),
      fig(num(d.pointer_sites), 'Zeigerstellen'),
      fig(size(d.compressed_bytes), 'gepackt'),
      fig(size(d.unpacked_bytes), 'entpackt')),
    h('dl', { class: 'kv kv-row' }, ...buckets.flatMap(([k, v]) => [h('dt', null, k.replace('<=', '≤ ')), h('dd', { class: 'mono tnum' }, num(v))])),
    w ? h('div', { class: 'gfx-window' },
      h('span', { class: 'badge ' + (w.complete ? 'b-mint' : 'b-amber') }, w.complete ? 'Fenster deckt alles ab' : 'Fenster lässt Grafiken aus'),
      h('span', { class: 'muted' }, `${num(w.covered)} im Fenster, ${num(w.outside)} außerhalb, davon ${num(w.outside_with_word_area)} groß genug für ein Wort`)) : null,
    h('h2', { class: 'gfx-h2' }, 'Die meistgenutzten Grafiken'),
    h('div', { class: 'table-scroll' }, h('table', { class: 'grid-table' },
      h('thead', null, h('tr', null, h('th', null, 'Offset'), h('th', { class: 'r' }, 'Zeiger'), h('th', { class: 'r' }, 'entpackt'), h('th', { class: 'r' }, 'gepackt'))),
      h('tbody', null, ...(d.top_by_pointer_sites || []).map((r) => h('tr', null,
        h('td', null, offsetButton(r.offset)), h('td', { class: 'r tnum' }, num(r.pointer_sites)),
        h('td', { class: 'r tnum' }, num(r.unpacked_bytes) + ' B'), h('td', { class: 'r tnum' }, num(r.compressed_bytes) + ' B')))))),
    h('div', { class: 'panel-actions' },
      h('button', { type: 'button', class: 'btn', onclick: () => saveFile('inventory.json', JSON.stringify(d, null, 1) + '\n') }, 'Bericht speichern (JSON)'),
      h('span', { class: 'muted gfx-hint' }, 'Dieselben Zahlen wie glyphwerk gfx inventory; der Bericht enthält keine ROM-Bytes.')));
}

/* ------------------------------------------------------------ Bildschirme */
function mountScreens(pane) {
  const list = h('ul', { class: 'gfx-grid', 'aria-label': 'Bildschirme' });
  const job = fileField('gfx-read-job', 'Job-Datei', 'Zeilen mit Position und erwartetem Text');
  const alphabet = fileField('gfx-read-alphabet', 'Alphabet', 'von „--check --alphabet“');
  const result = h('div', { class: 'gfx-out' });
  const read = async () => {
    try {
      const [j, a] = [await readJsonFile(job.input, 'Job-Datei'), await readJsonFile(alphabet.input, 'Alphabet')];
      if (!j || !a) { toast('Bitte Job-Datei und Alphabet wählen', 'err'); return; }
      clear(result).append(loading('Lese die Zeilen zurück …'));
      renderRead(result, await api('gfx/read', { job: j, alphabet: a }));
    } catch (e) { clear(result); fail(e, 'Lesen'); }
  };
  clear(pane).append(h('div', { class: 'gfx-pane-inner' },
    lead('Ganze Hintergründe (Kachelblock plus Kachelkarte), gefunden an ihrer Form. Die Vorschau zeigt Palettenindizes als Graustufen, nicht die Spielfarben.'),
    h('section', { class: 'gfx-box', 'aria-labelledby': 'gfx-read-h' },
      h('h2', { class: 'gfx-h2', id: 'gfx-read-h' }, 'Text zurücklesen'),
      h('p', { class: 'muted' }, 'Liest jede Zeile Pixel für Pixel mit dem Alphabet zurück. Kein OCR: was das Alphabet nicht kennt, wird „?“ mit seiner x-Position.'),
      job.row, alphabet.row,
      h('div', { class: 'panel-actions' }, h('button', { type: 'button', class: 'btn btn-primary', onclick: read }, 'Lesen')),
      result),
    h('h2', { class: 'gfx-h2' }, 'Bildschirme in dieser ROM'),
    list));
  loadScreens(list);
}

async function loadScreens(list) {
  clear(list).append(h('li', { class: 'gfx-loading' }, loading('Suche Bildschirme (bei 32 MB kann das dauern) …')));
  try {
    scr = scr || await api('gfx/screens');
    clear(list);
    if (!scr.rows.length) { list.append(h('li', { class: 'gfx-loading' }, emptyNote('Keine Bildschirme gefunden', 'Diese ROM hat keinen LZ77-Kachelblock mit passender 32×32-Kachelkarte.'))); return; }
    for (const r of scr.rows) {
      const src = imgUrl('gfx/screen.png', { sheet: r.sheet.toString(16), map: r.map.toString(16) });
      const name = `Kacheln ${hex(r.sheet, 7)}, Karte ${hex(r.map, 7)}`;
      list.append(h('li', null, h('button', { type: 'button', class: 'gfx-cell', 'aria-label': `Bildschirm: ${name}, ${r.tiles} Kacheln`,
        onclick: () => modal({ title: 'Bildschirm', wide: true, body: h('div', { class: 'gfx-screen-big' },
          h('div', { class: 'gfx-stage checker' }, h('img', { class: 'pixel', src, alt: 'Vorschau ' + name, width: '512', height: '512' })),
          h('p', { class: 'mono muted' }, `${name} · ${num(r.tiles)} Kacheln · Zeigerpaar bei ${hex(r.pointer_site, 7)}`)) }) },
      h('span', { class: 'gfx-thumb' }, h('img', { src, alt: '', loading: 'lazy', decoding: 'async', width: '128', height: '128' })),
      h('span', { class: 'gfx-meta' }, h('span', { class: 'mono gfx-off' }, hex(r.sheet, 7)), h('span', { class: 'gfx-tiles tnum' }, `${num(r.tiles)} Kacheln`)))));
    }
  } catch (e) { clear(list).append(h('li', { class: 'gfx-loading' }, emptyNote('Bildschirme nicht lesbar', e.message))); }
}

function renderRead(out, d) {
  clear(out).append(
    h('p', null, h('span', { class: 'badge ' + (d.ok ? 'b-mint' : 'b-red') }, `${num(d.matched)} von ${num(d.lines)} Zeilen stimmen`)),
    h('div', { class: 'table-scroll' }, h('table', { class: 'grid-table' },
      h('thead', null, h('tr', null, h('th', null, 'Bildschirm'), h('th', { class: 'r' }, 'Zeile'), h('th', null, 'erwartet'), h('th', null, 'gelesen'), h('th', null, 'Ergebnis'))),
      h('tbody', null, ...d.rows.map((r) => h('tr', null,
        h('td', null, r.screen), h('td', { class: 'r tnum' }, num(r.top)), h('td', null, r.expected), h('td', null, r.read),
        h('td', null, r.ok ? h('span', { class: 'badge b-mint' }, 'stimmt')
          : h('span', { class: 'badge b-red' }, r.unknown.length ? `unbekannt bei x = ${r.unknown.join(', ')}` : 'weicht ab'))))))));
}

/* ------------------------------------------------------------ Am Bildschirm (VRAM of the running game) */
function mountLive(pane) {
  const depth = h('select', { id: 'gfx-live-depth', class: 'input gfx-depth' },
    h('option', { value: '32' }, '4 bpp (16 Farben)'), h('option', { value: '64' }, '8 bpp (256 Farben)'));
  const sheet = h('input', { id: 'gfx-live-sheet', class: 'input mono', placeholder: 'z. B. 166DBC', maxlength: '10',
    onkeydown: (ev) => { if (ev.key === 'Enter') check(); } });
  const isPointer = h('input', { type: 'checkbox', id: 'gfx-live-pointer' });
  const minHits = h('input', { id: 'gfx-live-hits', class: 'input tnum', type: 'number', min: '0', step: '1', placeholder: '2' });
  const minRatio = h('input', { id: 'gfx-live-ratio', class: 'input tnum', type: 'number', min: '0', max: '1', step: '0.05', placeholder: 'leer = keiner' });
  const rawBytes = h('input', { id: 'gfx-live-bytes', class: 'input tnum', type: 'number', min: '1', step: '1', placeholder: 'leer = LZ77' });
  const rankOut = h('div', { class: 'gfx-out' });
  const checkOut = h('div', { class: 'gfx-out' });
  const failed = (out, e) => clear(out).append(e.status === 409 && /läuft nicht/.test(e.message)
    ? h('div', { class: 'gfx-out' }, emptyNote('Das Spiel läuft nicht', 'Starte es unter „Spielen“, öffne den Bildschirm mit der Grafik und prüfe dann hier.'),
      h('div', { class: 'panel-actions' }, h('button', { type: 'button', class: 'btn', onclick: () => go('spielen') }, 'Zu „Spielen“')))
    : emptyNote('Prüfung nicht möglich', e.message));
  async function scanAll() {
    clear(rankOut).append(loading('Vergleiche jede Grafik der ROM mit dem Videospeicher (beim ersten Mal einige Sekunden) …'));
    try {
      renderRanking(rankOut, await api('gfx/on-screen', { tile_size: Number(depth.value) }),
        (off) => { sheet.value = hex(off, 7); isPointer.checked = false; rawBytes.value = ''; check(); });
    } catch (e) { failed(rankOut, e); }
  }
  async function check() {
    const s = sheet.value.trim().replace(/^0x/i, '');
    if (!/^[0-9a-f]{1,8}$/i.test(s)) { toast('Offset als Hex-Zahl eingeben, z. B. 166DBC', 'err'); sheet.focus(); return; }
    clear(checkOut).append(loading('Prüfe den Bogen …'));
    try {
      renderProof(checkOut, await api('gfx/on-screen', { sheet: s, pointer: isPointer.checked, tile_size: Number(depth.value),
        min_hits: minHits.value, min_ratio: minRatio.value, sheet_bytes: rawBytes.value }));
    } catch (e) { failed(checkOut, e); }
  }
  clear(pane).append(h('div', { class: 'gfx-pane-inner' },
    lead('Welche Grafiken der ROM das laufende Spiel gerade im Videospeicher hat. So belegst du, dass ein übersetzter Schriftbogen wirklich am Bildschirm erscheint, ohne Speicherauszug (wie glyphwerk gfx on-screen).'),
    h('div', { class: 'field-row gfx-row' }, h('label', { class: 'label', for: 'gfx-live-depth' }, 'Farbtiefe'), depth),
    h('section', { class: 'gfx-box' },
      h('h2', { class: 'gfx-h2' }, 'Alles durchsuchen'),
      h('p', { class: 'muted' }, 'Ordnet jede komprimierte Grafik danach, wie viele ihrer Kacheln gerade im Videospeicher liegen. Leere und einfarbige Kacheln zählen nicht, sie stehen auf jedem Bildschirm.'),
      h('div', { class: 'panel-actions' }, h('button', { type: 'button', class: 'btn btn-primary', onclick: scanAll }, 'Bildschirm durchsuchen')),
      rankOut),
    h('section', { class: 'gfx-box' },
      h('h2', { class: 'gfx-h2' }, 'Einen Bogen belegen'),
      h('div', { class: 'gfx-live-form' },
        h('label', { class: 'label', for: 'gfx-live-sheet' }, 'Offset'), sheet,
        h('label', { class: 'gfx-check', for: 'gfx-live-pointer' }, isPointer, 'ist eine Zeigerstelle: der Zeiger dort sagt, wo der Bogen liegt'),
        h('label', { class: 'label', for: 'gfx-live-hits' }, 'Mindestens Kacheln'), minHits,
        h('label', { class: 'label', for: 'gfx-live-ratio' }, 'Mindestanteil (0 bis 1)'), minRatio,
        h('label', { class: 'label', for: 'gfx-live-bytes' }, 'Unkomprimiert: Bytes'), rawBytes),
      h('div', { class: 'panel-actions' }, h('button', { type: 'button', class: 'btn btn-primary', onclick: check }, 'Prüfen')),
      checkOut)));
}

const percent = (ratio) => Math.round(ratio * 100) + ' %';

function renderRanking(out, d, onProve) {
  if (!d.top.length) {
    clear(out).append(emptyNote('Keine Grafik erkannt', `Von ${num(d.screened_streams)} Grafiken liegt keine Kachel im Videospeicher. Unkomprimierte Grafiken sieht diese Suche nicht; sie lassen sich unten mit „Unkomprimiert: Bytes“ prüfen.`));
    return;
  }
  clear(out).append(
    h('div', { class: 'gfx-figs' },
      fig(num(d.screened_streams), 'Grafiken verglichen'),
      fig(num(d.matching_streams), 'mit Kacheln am Bildschirm'),
      fig(num(d.frame), 'Bild Nr.', 'Bildnummer des Emulators beim Lesen des Videospeichers')),
    h('div', { class: 'table-scroll' }, h('table', { class: 'grid-table' },
      h('thead', null, h('tr', null, h('th', null, 'Offset'), h('th', { class: 'r' }, 'Kacheln am Bildschirm'), h('th', null, 'Anteil'),
        h('th', { class: 'r' }, 'Zeiger'), h('th', null, h('span', { class: 'sr-only' }, 'Aktion')))),
      h('tbody', null, ...d.top.map((r) => {
        const off = parseInt(r.offset, 16);
        return h('tr', null,
          h('td', null, offsetButton(off)),
          h('td', { class: 'r tnum' }, `${num(r.hits)} von ${num(r.sheet_tiles)}`),
          h('td', { class: 'gfx-ratio' }, h('span', { class: 'gfx-ratio-bar', 'aria-hidden': 'true' }, h('span', { style: `width:${Math.round(r.ratio * 100)}%` })),
            h('span', { class: 'tnum' }, percent(r.ratio))),
          h('td', { class: 'r tnum' }, num(r.pointer_sites)),
          h('td', null, h('button', { type: 'button', class: 'btn btn-sm', onclick: () => onProve(off) }, 'Belegen')));
      })))),
    h('div', { class: 'panel-actions' },
      h('button', { type: 'button', class: 'btn', onclick: () => saveFile('on-screen.json', JSON.stringify(d, null, 1) + '\n') }, 'Bericht speichern (JSON)'),
      h('span', { class: 'muted gfx-hint' }, 'Derselbe Bericht wie glyphwerk gfx on-screen; er nennt Offsets und Zahlen, keine Pixel.')));
}

function renderProof(out, d) {
  const where = d.sheet_offset || d.offset;
  clear(out).append(
    h('p', { class: 'gfx-verdict' }, h('span', { class: 'badge ' + (d.ok ? 'b-mint' : 'b-amber') }, d.ok ? 'Am Bildschirm belegt' : 'Nicht belegt')),
    h('div', { class: 'gfx-figs' },
      fig(`${num(d.hits)} von ${num(d.sheet_tiles)}`, 'Kacheln am Bildschirm', 'Nur Kacheln mit Form zählen; leere und einfarbige Kacheln beweisen nichts.'),
      fig(percent(d.ratio), 'Anteil des Bogens'),
      fig(num(d.frame), 'Bild Nr.', 'Bildnummer des Emulators beim Lesen des Videospeichers'),
      fig(d.rom_sha256.slice(0, 8), 'ROM (SHA-256)', d.rom_sha256)),
    d.pointer_site ? h('p', { class: 'muted' }, `Zeigerstelle ${d.pointer_site} zeigt auf ${d.sheet_offset}.`) : null,
    h('div', { class: 'panel-actions' },
      h('button', { type: 'button', class: 'btn', onclick: () => saveFile(`on-screen_${where}.json`, JSON.stringify(d, null, 1) + '\n') }, 'Beleg speichern (JSON)'),
      h('span', { class: 'muted gfx-hint' }, d.ok
        ? 'Der Beleg nennt Bild und ROM-Hash; damit kann der Bogen im Status-Bericht als am Bildschirm belegt gelten.'
        : 'Ist der Bildschirm mit dieser Grafik gerade offen? Bei 256-Farben-Grafik die Farbtiefe umstellen.')));
}

/* ------------------------------------------------------------ Vollständigkeit */
const REPORTS = [
  ['coverage', 'Abdeckung', 'welche Grafiken gelesen wurden und ob noch ein Wort übrig ist'],
  ['objects', 'OBJ-Frames', 'von glyphwerk gfx obj-frames'],
  ['gate', 'Asset-Gate', 'Basis gegen gepatchte ROM'],
  ['status', 'Status der Schriftbögen', 'von Hand gepflegt: übersetzt, am Bildschirm belegt'],
];

function mountCompletion(pane) {
  const fields = Object.fromEntries(REPORTS.map(([k, label, hint]) => [k, fileField('gfx-c-' + k, label, hint)]));
  const invField = fileField('gfx-c-inventory', 'Inventur (optional)', 'leer = Inventur der offenen ROM');
  const out = h('div', { class: 'gfx-out' });
  const run = async () => {
    try {
      const reports = {};
      for (const [k, label] of REPORTS) {
        reports[k] = await readJsonFile(fields[k].input, label);
        if (!reports[k]) { toast(`Bitte „${label}“ wählen`, 'err'); return; }
      }
      const inventory = await readJsonFile(invField.input, 'Inventur');
      if (inventory) reports.inventory = inventory;
      clear(out).append(loading('Berechne das Urteil …'));
      renderCompletion(out, await api('gfx/completion', { reports }));
    } catch (e) { clear(out); fail(e, 'Urteil'); }
  };
  clear(pane).append(h('div', { class: 'gfx-pane-inner' },
    lead('Ein Urteil aus den Prüfberichten, nachrechenbar: dieselben Berichte geben immer dasselbe Ergebnis (wie glyphwerk gfx completion).'),
    h('section', { class: 'gfx-box' }, ...REPORTS.map(([k]) => fields[k].row), invField.row,
      h('div', { class: 'panel-actions' }, h('button', { type: 'button', class: 'btn btn-primary', onclick: run }, 'Urteil berechnen'))),
    out));
}

function renderCompletion(out, d) {
  const r = d.record, sheets = r.text_sheets || {};
  clear(out).append(
    h('p', { class: 'gfx-verdict' }, h('span', { class: 'badge ' + (d.complete ? 'b-mint' : 'b-amber') }, d.complete ? 'Grafik vollständig' : 'Noch nicht vollständig')),
    d.open.length ? h('ul', { class: 'gfx-open' }, ...d.open.map((reason) => h('li', null, reason))) : null,
    h('div', { class: 'gfx-figs' },
      fig(num(r.lz77 ? r.lz77.referenced_assets : null), 'Grafiken (LZ77)'),
      fig(num(r.readable_text_open), 'lesbare Wörter offen'),
      fig(num(sheets.translated), 'Schriftbögen übersetzt'),
      fig(num(sheets.verified_on_screen), 'davon am Bildschirm belegt')),
    h('div', { class: 'panel-actions' },
      h('button', { type: 'button', class: 'btn', onclick: () => saveFile('completion.md', d.markdown, 'text/markdown') }, 'Bericht speichern (Markdown)'),
      h('button', { type: 'button', class: 'btn', onclick: () => saveFile('completion.json', JSON.stringify(r, null, 1) + '\n') }, 'Datensatz speichern (JSON)')));
}
