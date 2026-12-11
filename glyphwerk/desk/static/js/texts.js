// Texte: search all pointed-at texts, page through them, preview each 1:1 in the game's own font.
import { api, h, $, clear, icon, toast, fail, state, on, num, seg, emptyNote, loading, go, baseName } from './core.js';

const N = 100, BOX_W = 240, BOX_H = 48, MAXW = 213, OKW = 200;
const FC_ARGS = { 0x01: 1, 0x02: 1, 0x03: 1, 0x05: 1, 0x06: 1, 0x08: 1, 0x0C: 1, 0x0D: 1, 0x0E: 1, 0x11: 1, 0x12: 1, 0x13: 1, 0x14: 1, 0x04: 3, 0x0B: 2, 0x10: 2 };
const FD_NAMES = { 0x01: 'SPL', 0x02: 'V1', 0x03: 'V2', 0x04: 'V3', 0x05: 'KUM', 0x06: 'RIV', 0x07: 'VER', 0x08: 'AQU', 0x09: 'MAG', 0x0A: 'ARC', 0x0B: 'GRO', 0x0C: 'ARC', 0x0D: 'GRO' };

let root, input, compareSel, list, meta, pager, font = null, fontErr = '', q = '', ab = 0, vergleich = '', ctl = null, scale = Number(localStorage.getItem('gw.textScale') || 2);

export function mount(el) {
  root = el;
  input = h('input', { class: 'input input-lg', type: 'search', placeholder: 'Text, Original oder Adresse (z. B. 0173900) …', 'aria-label': 'Texte durchsuchen',
    onkeydown: (ev) => { if (ev.key === 'Enter') go('texte', input.value.trim() ? { q: input.value.trim() } : null); } });
  compareSel = h('select', { class: 'input', 'aria-label': 'Vergleichs-ROM', onchange: () => { vergleich = compareSel.value; localStorage.setItem('gw.vergleich', vergleich); ab = 0; load(); } });
  meta = h('div', { class: 'panel-meta' });
  list = h('ol', { class: 'textlist' });
  pager = h('div', { class: 'pager' });
  root.append(h('div', { class: 'page' },
    h('div', { class: 'viewbar' }, h('h1', { class: 'view-title' }, 'Texte'),
      h('form', { class: 'text-search', onsubmit: (ev) => { ev.preventDefault(); go('texte', input.value.trim() ? { q: input.value.trim() } : null); } }, input,
        h('button', { type: 'submit', class: 'btn btn-primary' }, icon('search'), 'Suchen')),
      h('span', { class: 'spacer' }),
      h('label', { class: 'inline-label' }, 'Vergleich', compareSel),
      h('span', { class: 'inline-label' }, 'Vorschau', seg([{ value: 1, label: '1×' }, { value: 2, label: '2×' }], scale, (v) => { scale = v; localStorage.setItem('gw.textScale', v); for (const c of root.querySelectorAll('canvas.tb')) sizeCanvas(c); }, 'Vorschaugröße'))),
    h('div', { class: 'text-legend' }, meta, h('span', { class: 'spacer' }),
      h('span', { class: 'legend' }, h('i', { class: 'lg lg-ok' }), '≤ 200 px'), h('span', { class: 'legend' }, h('i', { class: 'lg lg-warn' }), '≤ 213 px'), h('span', { class: 'legend' }, h('i', { class: 'lg lg-err' }), 'zu breit')),
    h('div', { class: 'scroll text-scroll' }, list, pager)));
  on('context-changed', () => { if (!root.hidden) { fillCompare(); } });
  on('rom-changed', () => { font = null; fontErr = ''; clear(list); });
}

let fontReady = Promise.resolve();
export function show(params) {
  fillCompare();
  if (!font && !fontErr) fontReady = loadFont();
  const nq = params.get('q') || '';
  const nab = Number(params.get('ab') || 0);
  input.value = nq;
  if (nq !== q || nab !== ab || !list.childElementCount) { q = nq; ab = nab; load(); }
}

function fillCompare() {
  const st = state.status || {};
  const langs = (st.profile?.sprachprofile || []).filter((l) => l.crc32 !== st.rom?.crc32 && l.rom);
  const saved = localStorage.getItem('gw.vergleich') || '';
  clear(compareSel).append(h('option', { value: '' }, langs.length ? 'ohne' : 'ohne (kein zweites Sprachprofil)'),
    langs.map((l) => h('option', { value: l.rom }, `${(l.sprache || '?').toUpperCase()} ${l.linie || ''} · ${baseName(l.rom)}`)));
  compareSel.disabled = !langs.length;
  vergleich = langs.some((l) => l.rom === saved) ? saved : '';
  compareSel.value = vergleich;
}

async function loadFont() {
  try {
    const f = await api('font');
    const im = new Image();
    im.src = 'data:image/png;base64,' + f.png;
    await im.decode();
    font = { img: im, widths: f.widths };
    for (const c of list.querySelectorAll('canvas.tb')) paint(c);
  } catch (e) { fontErr = e.message; for (const c of list.querySelectorAll('canvas.tb')) paint(c); }
}

async function load() {
  if (ctl) ctl.abort();
  ctl = new AbortController();
  clear(list).append(h('li', null, loading(q ? `Suche „${q}“ …` : 'Lese Texte …')));
  clear(pager);
  meta.textContent = '';
  try {
    const p = new URLSearchParams({ q, ab: String(ab), n: String(N) });
    if (vergleich) p.set('vergleich', vergleich);
    const [d] = await Promise.all([api('texts?' + p.toString(), undefined, { signal: ctl.signal }), fontReady]);
    render(d);
  } catch (e) {
    if (e.name === 'AbortError') return;
    clear(list).append(h('li', null, emptyNote('Texte nicht lesbar', e.message)));
  }
}

function render(d) {
  clear(list);
  meta.textContent = q
    ? `${num(d.hits)} Treffer für „${q}“ in ${num(d.total)} Texten`
    : `${num(d.total)} Texte mit Zeiger`;
  if (!d.rows.length) { list.append(h('li', null, emptyNote('Kein Text gefunden', q ? 'Anders schreiben, oder nach der Adresse suchen (7 Hex-Ziffern).' : ''))); return; }
  d.rows.forEach((r, i) => {
    const c = h('canvas', { class: 'tb', 'aria-label': 'Vorschau in Spielschrift' });
    c._raw = r.raw;
    paint(c);
    const flags = c._flags || {};
    list.append(h('li', { class: 'text-row' + (flags.over ? ' over' : '') },
      h('div', { class: 'text-meta' },
        h('span', { class: 'mono text-adr' }, r.adr),
        h('span', { class: 'muted tnum' }, r.zeiger === 1 ? '1 Zeiger' : `${num(r.zeiger)} Zeiger`),
        flags.boxes ? h('span', { class: 'muted tnum' }, flags.boxes === 1 ? '1 Box' : `${flags.boxes} Boxen`) : null,
        flags.over ? h('span', { class: 'badge b-red' }, 'zu breit') : flags.tight ? h('span', { class: 'badge b-amber' }, 'knapp') : null),
      h('div', { class: 'text-preview' }, c),
      h('div', { class: 'text-strings' },
        h('p', { class: 'mono text-cur' }, r.text),
        r.original ? h('p', { class: 'mono text-orig' }, r.original) : null,
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => reviewText(r) }, 'KI-Review'))));
  });
  const pages = Math.ceil(d.hits / N), page = Math.floor(ab / N) + 1;
  if (pages > 1) {
    const goPage = (p) => { const params = { ab: String((p - 1) * N) }; if (q) params.q = q; go('texte', params); };
    pager.append(
      h('button', { type: 'button', class: 'btn btn-sm', disabled: page <= 1, onclick: () => goPage(page - 1) }, '‹ Zurück'),
      h('span', { class: 'tnum' }, `Seite ${num(page)} von ${num(pages)} · ${num(ab + 1)}–${num(Math.min(ab + N, d.hits))}`),
      h('button', { type: 'button', class: 'btn btn-sm', disabled: page >= pages, onclick: () => goPage(page + 1) }, 'Weiter ›'));
  }
  root.querySelector('.text-scroll').scrollTop = 0;
}

function reviewText(row) {
  const provider = h('select', { class: 'input', 'aria-label': 'Lokaler Anbieter' },
    h('option', { value: 'ollama' }, 'Ollama'), h('option', { value: 'lm-studio' }, 'LM Studio'));
  const model = h('input', { class: 'input', required: true, maxlength: '160', placeholder: 'Modellname',
    value: localStorage.getItem('gw.reviewModel') || '', 'aria-label': 'Modellname' });
  const creative = h('input', { type: 'checkbox' });
  const result = h('div', { 'aria-live': 'polite' });
  const request = h('button', { type: 'submit', class: 'btn btn-primary' }, 'Lokal prüfen');
  const dialog = h('dialog', { class: 'pcard' });
  const close = h('button', { type: 'button', class: 'btn', onclick: () => dialog.close() }, 'Schließen');
  dialog.append(h('h2', null, `KI-Review · ${row.adr}`), h('p', { class: 'mono' }, row.text),
    h('form', { class: 'form-actions', onsubmit: async (ev) => {
      ev.preventDefault();
      request.disabled = true;
      clear(result).append('Lokales Modell prüft …');
      try {
        localStorage.setItem('gw.reviewModel', model.value.trim());
        const draft = await api('texts/review', { address: row.adr, provider: provider.value,
          model: model.value.trim(), creative: creative.checked });
        if (dialog.open) showDraft(draft);
      } catch (e) { clear(result).append(e.message); }
      finally { request.disabled = false; }
    } }, provider, model, h('label', null, creative, 'Namen oder Stil prüfen'), request),
    result, close);
  dialog.addEventListener('close', () => dialog.remove(), { once: true });
  document.body.append(dialog);
  dialog.showModal();

  function showDraft(draft) {
    const text = h('textarea', { class: 'input', rows: '4', maxlength: '1200',
      'aria-label': 'Freizugebender Text', value: draft.suggestion });
    const resolved = h('input', { type: 'checkbox' });
    const notice = h('p', { 'aria-live': 'polite' });
    const yes = h('button', { type: 'button', class: 'btn btn-primary', onclick: () => decide(true) }, 'Vorschlag freigeben');
    const no = h('button', { type: 'button', class: 'btn', onclick: () => decide(false) }, 'Verwerfen');
    clear(result).append(h('p', null, draft.reason), text,
      draft.creative ? h('label', null, resolved, 'Ich habe Namen oder Stil selbst entschieden') : null,
      h('div', { class: 'form-actions' }, yes, no), notice);
    async function decide(approve) {
      yes.disabled = no.disabled = true;
      try {
        const reply = await api('texts/review/decide', { id: draft.id, approve, text: text.value, resolved: resolved.checked });
        clear(result).append(reply.status === 'approved' ? 'Freigegeben und lokal vorgemerkt.' : 'Vorschlag verworfen.');
      } catch (e) { notice.textContent = e.message; yes.disabled = no.disabled = false; }
    }
  }
}

/* ------------------------------------------------------------------ layout like the game */
function layoutText(raw) {
  const b = raw.match(/../g)?.map((x) => parseInt(x, 16)) || [];
  const W = font?.widths || [];
  const boxes = [];
  let box = [[]], line = box[0];
  const newLine = () => { if (box.length >= 2) { box = [[]]; boxes.push(box); } else box.push([]); line = box[box.length - 1]; };
  boxes.push(box);
  for (let i = 0; i < b.length; i++) {
    const c = b[i];
    if (c === 0xFF) break;
    if (c === 0xFE || c === 0xFA) { newLine(); continue; }
    if (c === 0xFB) { box = [[]]; boxes.push(box); line = box[0]; continue; }
    if (c === 0xFC) { const a = b[i + 1]; i += 1 + (FC_ARGS[a] || 0); continue; }
    if (c === 0xFD) { line.push({ ph: FD_NAMES[b[i + 1]] || 'FD', w: 42 }); i += 1; continue; }
    if (c === 0xF8 || c === 0xF9) { i += 1; continue; }
    line.push({ g: c, w: W[c] ?? 6 });
  }
  return boxes.filter((bx, k) => k === 0 || bx.some((l) => l.length));
}

function sizeCanvas(c) {
  c.style.width = c.width * scale + 'px';
  c.style.height = c.height * scale + 'px';
}

function paint(c) {
  const boxes = layoutText(c._raw || '');
  const show = Math.min(boxes.length, 6);
  const gap = 4;
  c.width = BOX_W;
  c.height = show * BOX_H + (show - 1) * gap + (boxes.length > show ? 12 : 0);
  sizeCanvas(c);
  const g = c.getContext('2d');
  g.imageSmoothingEnabled = false;
  let over = false, tight = false;
  for (let k = 0; k < show; k++) {
    const y0 = k * (BOX_H + gap);
    // the dialogue frame: white field with a thin frame, like the in-game box
    g.fillStyle = '#f8f8f8'; g.fillRect(0, y0, BOX_W, BOX_H);
    g.fillStyle = '#d8d8e0'; g.fillRect(0, y0, BOX_W, 1); g.fillRect(0, y0 + BOX_H - 1, BOX_W, 1); g.fillRect(0, y0, 1, BOX_H); g.fillRect(BOX_W - 1, y0, 1, BOX_H);
    // limit guide at 213 px
    g.fillStyle = 'rgba(255,107,107,0.35)'; g.fillRect(8 + MAXW, y0 + 4, 1, BOX_H - 8);
    boxes[k].forEach((ln, li) => {
      const ly = y0 + 8 + li * 16;
      const width = ln.reduce((s, x) => s + x.w, 0);
      if (width > MAXW) { over = true; g.fillStyle = 'rgba(255,107,107,0.28)'; g.fillRect(8 + MAXW, ly, Math.min(width - MAXW, BOX_W - 8 - MAXW), 16); }
      else if (width > OKW) tight = true;
      let x = 8;
      for (const ch of ln) {
        if (ch.ph) {
          g.fillStyle = '#dfe7ff'; g.fillRect(x, ly + 1, ch.w - 1, 13);
          g.fillStyle = '#5470b8'; g.fillRect(x, ly + 1, ch.w - 1, 1); g.fillRect(x, ly + 13, ch.w - 1, 1);
          g.font = '9px "Cascadia Mono", Consolas, monospace'; g.fillStyle = '#2a3f80'; g.textBaseline = 'top';
          g.fillText(ch.ph, x + 3, ly + 3);
        } else if (font) {
          g.drawImage(font.img, (ch.g % 16) * 16, (ch.g >> 4) * 16, 16, 16, x, ly, 16, 16);
        } else {
          g.fillStyle = '#c8c8c0'; g.fillRect(x, ly + 4, Math.max(1, ch.w - 1), 8);
        }
        x += ch.w;
      }
      // width bar under the line
      if (ln.length) {
        g.fillStyle = width > MAXW ? '#ff6b6b' : width > OKW ? '#f0b54a' : '#3fbf95';
        g.fillRect(8, ly + 15, Math.min(width, BOX_W - 8), 1);
      }
    });
  }
  if (boxes.length > show) {
    g.font = '10px "Segoe UI", sans-serif'; g.fillStyle = '#9aa3ad'; g.textBaseline = 'top';
    g.fillText(`+ ${boxes.length - show} weitere Boxen`, 2, show * (BOX_H + gap));
  }
  c._flags = { over, tight, boxes: boxes.length };
}
