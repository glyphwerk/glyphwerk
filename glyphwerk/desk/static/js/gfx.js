// Grafik: every LZ77 block that decodes to whole 4bpp tiles, as a paged grid, with a detail inspector.
import { api, h, $, $$, clear, icon, imgUrl, toast, fail, on, num, hex, emptyNote, loading, go } from './core.js';
import { openGlyphOCR } from './glyph-ocr.js';

const N = 120, CELL = 128;
let root, grid, pager, meta, detail, jump, ab = 0, total = 0, rows = [], sel = null, opts = { w: 16, pal: '', zoom: 3 };

export function mount(el) {
  root = el;
  jump = h('input', { class: 'input mono', placeholder: 'Offset, z. B. 166DBC', 'aria-label': 'Zu Offset springen', maxlength: '8',
    onkeydown: (ev) => { if (ev.key === 'Enter') doJump(); } });
  meta = h('div', { class: 'panel-meta' });
  pager = h('div', { class: 'pager pager-inline' });
  grid = h('ul', { class: 'gfx-grid', 'aria-label': 'Grafiken' });
  detail = h('aside', { class: 'gfx-detail', 'aria-label': 'Grafik im Detail', hidden: true });
  root.append(h('div', { class: 'page' },
    h('div', { class: 'viewbar' }, h('h1', { class: 'view-title' }, 'Grafik'), meta, h('span', { class: 'spacer' }),
      h('button', { type: 'button', class: 'btn', onclick: openGlyphOCR }, 'Text im Spielbild'),
      h('div', { class: 'field-row tight' }, jump, h('button', { type: 'button', class: 'btn', onclick: doJump }, 'Öffnen')), pager),
    h('div', { class: 'gfx-body' }, h('div', { class: 'scroll gfx-scroll' }, grid), detail)));
  on('rom-changed', () => { rows = []; sel = null; detail.hidden = true; });
}

export function show(params) {
  const nab = Number(params.get('ab') || 0);
  if (params.get('off')) openDetail({ offset: parseInt(params.get('off'), 16) });
  if (nab !== ab || !rows.length) { ab = nab; load(); }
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
