// Spielen: the game screen (frame stream, keys), the tool row, the state film strip with rewind, and the side panel.
import { api, h, $, $$, clear, icon, imgUrl, toast, fail, state, on, emit, popupMenu, confirmDialog, num, fmtSec, seg, baseName } from './core.js';
import * as side from './sidebar.js';

const W = 240, H = 160, FRAME = W * H * 4, PACKET = 4 + FRAME;
const KEYMAP = { ArrowUp: 'UP', ArrowDown: 'DOWN', ArrowLeft: 'LEFT', ArrowRight: 'RIGHT', x: 'A', X: 'A', z: 'B', Z: 'B', y: 'B', Y: 'B',
  Enter: 'START', Backspace: 'SELECT', a: 'L', A: 'L', s: 'R', S: 'R' };
const SPEEDS = [{ value: 1, label: '1×' }, { value: 2, label: '2×' }, { value: 4, label: '4×' }, { value: 8, label: '8×' }, { value: 0, label: 'max', title: 'So schnell wie möglich' }];

let root, canvas, ctx, img, stageBox, stageWrap, frameLabel, fpsLabel, pauseBtn, speedSeg, scaleSeg, film, filmList, rewindInput, rewindOut, rewindMax, nowMarker;
let active = false, streamCtl = null, latest = null, spare = null, drawPending = false, frameNo = 0, gotFrame = false;
let scale = localStorage.getItem('gw.scale') || 'fit';
let held = new Set(), turbo = false, speedBefore = 1;
let states = [], lastRestored = null, snapCount = -1;

export function mount(el) {
  root = el;
  canvas = h('canvas', { width: W, height: H, class: 'screen', 'aria-hidden': 'true' });
  ctx = canvas.getContext('2d', { alpha: false });
  img = ctx.createImageData(W, H);
  ctx.fillStyle = '#0b0c0f'; ctx.fillRect(0, 0, W, H);

  stageBox = h('div', { class: 'stage', tabindex: '0', role: 'application',
    'aria-label': 'Spielbildschirm. Klicken oder fokussieren, dann steuern: Pfeile, X = A, Z = B, Enter = Start, Rücktaste = Select, A und S = L und R.',
    onkeydown: keyDown, onkeyup: keyUp, onblur: releaseAll, onmousedown: () => stageBox.focus() },
  canvas, h('div', { class: 'stage-focus-hint', 'aria-hidden': 'true' }, 'Zum Steuern ins Bild klicken'));
  stageWrap = h('div', { class: 'stage-wrap' }, stageBox);

  pauseBtn = h('button', { type: 'button', class: 'btn btn-icon', onclick: togglePause });
  speedSeg = seg(SPEEDS, 1, setSpeed, 'Tempo');
  scaleSeg = seg([{ value: '2', label: '2×' }, { value: '3', label: '3×' }, { value: '4', label: '4×' }, { value: 'fit', label: 'Einpassen', title: 'Größter ganzzahliger Faktor, der passt' }],
    scale, (v) => { scale = v; localStorage.setItem('gw.scale', v); layout(); }, 'Vergrößerung');
  frameLabel = h('span', { class: 'mono tnum' }, '–');
  fpsLabel = h('span', { class: 'mono tnum' }, '–');

  const tools = h('div', { class: 'toolrow', role: 'toolbar', 'aria-label': 'Emulator' },
    h('div', { class: 'toolgroup' }, pauseBtn,
      h('button', { type: 'button', class: 'btn btn-icon', 'aria-label': 'Neustart', title: 'Neustart', onclick: doReset }, icon('reset'))),
    h('div', { class: 'toolgroup' }, h('span', { class: 'label' }, 'Tempo'), speedSeg),
    h('div', { class: 'toolgroup' },
      h('button', { type: 'button', class: 'btn btn-icon', 'aria-label': 'Bildschirmfoto', title: 'Bildschirmfoto als PNG', onclick: shot }, icon('camera')),
      h('button', { type: 'button', class: 'btn btn-icon', 'aria-label': 'Spielstand als .sav sichern', title: 'Spielstand als .sav sichern', onclick: saveFile }, icon('disk')),
      h('button', { type: 'button', class: 'btn btn-icon', 'aria-label': 'Vollbild', title: 'Vollbild', onclick: fullscreen }, icon('expand'))),
    h('div', { class: 'toolgroup toolgroup-end' }, scaleSeg),
    h('div', { class: 'toolstats' }, h('span', null, 'Bild ', frameLabel), h('span', null, fpsLabel, ' B/s')));

  const keys = h('p', { class: 'keyline' },
    keyHint('Pfeile', 'bewegen'), keyHint('X', 'A'), keyHint('Z', 'B'), keyHint('Enter', 'Start'), keyHint('Rücktaste', 'Select'),
    keyHint('A/S', 'L/R'), keyHint('Leertaste halten', 'schnell'), keyHint('F2', 'Zustand'), keyHint('F4', 'letzter Zustand'));

  const stageCol = h('div', { class: 'stage-col' }, stageWrap, h('div', { class: 'stage-under' }, tools, keys));

  // film strip
  filmList = h('ol', { class: 'film-list', 'aria-label': 'Gespeicherte Zustände' });
  nowMarker = h('li', { class: 'film-now', 'aria-hidden': 'true' }, h('span', { class: 'film-now-label' }, 'jetzt'));
  rewindInput = h('input', { type: 'range', min: '0', max: '0', step: '0.5', value: '0', class: 'rewind-range', 'aria-label': 'Sekunden zurückspulen',
    oninput: () => rewindPreview(), onchange: () => rewindCommit() });
  rewindOut = h('output', { class: 'mono tnum rewind-out' }, '0,0 s');
  rewindMax = h('span', { class: 'mono tnum' }, '');
  film = h('section', { class: 'film', 'aria-label': 'Zustands-Filmstreifen' },
    h('div', { class: 'film-head' },
      h('h2', { class: 'label' }, 'Zustände'),
      h('button', { type: 'button', class: 'btn btn-sm btn-primary', onclick: () => snapshot(), title: 'Zustand festhalten (F2)' }, icon('plus'), 'Zustand', h('kbd', null, 'F2')),
      h('button', { type: 'button', class: 'btn btn-sm btn-ghost', onclick: importState, title: 'mGBA-Zustand (.ss0 …) laden' }, icon('folder'), 'Laden …')),
    h('div', { class: 'film-strip' }, filmList),
    h('div', { class: 'rewind' },
      h('div', { class: 'rewind-head' }, icon('rewind'), h('span', { class: 'label' }, 'Rückspulen'), rewindOut),
      h('div', { class: 'rewind-track' }, rewindInput, h('div', { class: 'rewind-ticks', 'aria-hidden': 'true' })),
      h('div', { class: 'rewind-scale', 'aria-hidden': 'true' }, rewindMax, h('span', { class: 'mono' }, 'jetzt'))));

  const aside = side.mount();
  root.append(h('div', { class: 'play' }, stageCol, aside, film));

  new ResizeObserver(layout).observe(stageWrap);
  document.addEventListener('fullscreenchange', layout);
  on('status', onStatus);
  on('states-changed', loadStates);
}

function keyHint(k, what) { return h('span', { class: 'keyhint' }, h('kbd', null, k), ' ', what); }

export function show(params) {
  active = true;
  side.show(params);
  if (!gotFrame) firstFrame();
  startStream();
  loadStates();
  layout();
}
export function hide() {
  active = false;
  side.hide();
  releaseAll();
  if (streamCtl) { streamCtl.abort(); streamCtl = null; }
}

/* ------------------------------------------------------------------ layout: integer scale only */
function layout() {
  if (!stageWrap) return;
  const fs = document.fullscreenElement === stageBox;
  const aw = fs ? innerWidth : stageWrap.clientWidth - 16;
  const ah = fs ? innerHeight : stageWrap.clientHeight - 16;
  const fit = Math.max(1, Math.floor(Math.min(aw / W, ah / H)));
  let s = scale === 'fit' || fs ? fit : Math.min(Number(scale), fit);
  canvas.style.width = W * s + 'px';
  canvas.style.height = H * s + 'px';
  stageBox.dataset.scale = s + '×';
  stageBox.title = `${s}× (${W * s} × ${H * s} px)`;
}

/* ------------------------------------------------------------------ frames */
async function firstFrame() {
  try {
    const r = await fetch(imgUrl('emu/frame'), { cache: 'no-store' });
    if (!r.ok) return;
    const b = new Uint8Array(await r.arrayBuffer());
    if (b.length >= FRAME && !gotFrame) { const p = new Uint8Array(PACKET); p.set(b.subarray(0, FRAME), 4); latest = p; schedule(); }
  } catch { /* stream will follow */ }
}

async function startStream() {
  if (streamCtl || !active) return;
  const ctl = new AbortController();
  streamCtl = ctl;
  try {
    const res = await fetch(imgUrl('emu/stream'), { signal: ctl.signal, cache: 'no-store' });
    if (!res.ok || !res.body) throw new Error('HTTP ' + res.status);
    const reader = res.body.getReader();
    let buf = new Uint8Array(PACKET), fill = 0;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      let off = 0;
      while (off < value.length) {
        const n = Math.min(PACKET - fill, value.length - off);
        buf.set(value.subarray(off, off + n), fill);
        fill += n; off += n;
        if (fill === PACKET) {
          const done2 = buf;
          buf = spare && spare !== latest ? spare : new Uint8Array(PACKET);
          spare = latest; latest = done2; fill = 0;
          schedule();
        }
      }
    }
  } catch (e) {
    if (e.name === 'AbortError') return;
  }
  if (streamCtl === ctl) streamCtl = null;
  if (active) setTimeout(startStream, 1000);
}

function schedule() {
  if (drawPending) return;
  drawPending = true;
  requestAnimationFrame(draw);
}
function draw() {
  drawPending = false;
  const p = latest;
  if (!p) return;
  frameNo = p[0] | (p[1] << 8) | (p[2] << 16) | (p[3] << 24);
  const d = img.data;
  d.set(p.subarray(4, PACKET));
  for (let i = 3; i < FRAME; i += 4) d[i] = 255;
  ctx.putImageData(img, 0, 0);
  gotFrame = true;
  if (frameNo) frameLabel.textContent = num(frameNo >>> 0);
}

/* ------------------------------------------------------------------ keys */
function keyDown(ev) {
  if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
  if (ev.key === ' ') { ev.preventDefault(); if (!turbo && !ev.repeat) { turbo = true; speedBefore = state.status?.emu?.speed ?? 1; control({ action: 'speed', speed: 0 }); } return; }
  const k = KEYMAP[ev.key];
  if (!k) return;
  ev.preventDefault();
  if (!held.has(k)) { held.add(k); sendKeys(); }
}
function keyUp(ev) {
  if (ev.key === ' ') { ev.preventDefault(); if (turbo) { turbo = false; control({ action: 'speed', speed: speedBefore }); } return; }
  const k = KEYMAP[ev.key];
  if (!k) return;
  ev.preventDefault();
  // the same GBA key can sit on two keys (Z/Y): only release when none of them is down any more
  held.delete(k);
  sendKeys();
}
function releaseAll() {
  if (turbo) { turbo = false; control({ action: 'speed', speed: speedBefore }); }
  if (held.size) { held.clear(); sendKeys(); }
}
let keyChain = Promise.resolve();
function sendKeys() {
  const keys = [...held];
  keyChain = keyChain.then(() => api('emu/keys', { keys }).catch(() => {}));
}

/* ------------------------------------------------------------------ controls */
async function control(body) {
  try { await api('emu/control', body); emit('refresh-status'); } catch (e) { fail(e); }
}
function togglePause() { control({ action: 'toggle' }); }
function setSpeed(v) { control({ action: 'speed', speed: v }); }
async function doReset() {
  const ok = await confirmDialog({ title: 'Spiel neu starten?', text: 'Das Spiel startet von vorn. Gespeicherte Zustände bleiben in der Liste.', ok: 'Neu starten' });
  if (ok) { await control({ action: 'reset' }); toast('Neu gestartet'); }
}
async function shot() {
  try { const r = await api('emu/screenshot', null); toast(r.path, 'ok', { title: 'Bildschirmfoto gesichert', mono: true }); } catch (e) { fail(e, 'Bildschirmfoto'); }
}
async function saveFile() {
  try { const r = await api('emu/savefile', {}); toast(r.path, 'ok', { title: 'Spielstand gesichert', mono: true }); } catch (e) { fail(e, 'Spielstand sichern'); }
}
function fullscreen() {
  if (document.fullscreenElement) document.exitFullscreen();
  else stageBox.requestFullscreen().then(() => stageBox.focus()).catch((e) => fail(e));
}

function onStatus(st) {
  const emu = st.emu || {};
  if (!pauseBtn) return;
  clear(pauseBtn).append(icon(emu.paused ? 'play' : 'pause'));
  pauseBtn.setAttribute('aria-label', emu.paused ? 'Weiter' : 'Pause');
  pauseBtn.title = emu.paused ? 'Weiter' : 'Pause';
  pauseBtn.classList.toggle('is-paused', !!emu.paused);
  stageBox.classList.toggle('paused', !!emu.paused);
  if (!turbo) speedSeg.set(emu.speed === 0 ? 0 : Math.round(emu.speed || 1));
  fpsLabel.textContent = emu.paused ? '0' : (emu.fps ?? 0).toLocaleString('de-DE', { maximumFractionDigits: 1 });
  if (emu.paused && emu.frame) frameLabel.textContent = num(emu.frame);
  const rs = emu.rewind_seconds || 0;
  if (document.activeElement !== rewindInput) {
    rewindInput.max = String(rs);
    rewindInput.disabled = rs <= 0;
    rewindMax.textContent = '−' + fmtSec(rs) + ' s';
    ticks(rs);
  }
  if (emu.snapshots !== snapCount && active) loadStates();
}

/* ------------------------------------------------------------------ states / film strip */
export async function snapshot(name) {
  try {
    const r = await api('emu/state', { action: 'snapshot', name: name || '' });
    lastRestored = r.id;
    await loadStates();
    toast('Zustand „' + r.name + '“ festgehalten');
  } catch (e) { fail(e, 'Zustand'); }
}
export async function restoreLast() {
  if (!states.length) await loadStates();
  const s = states[states.length - 1];
  if (!s) { toast('Noch kein Zustand – F2 hält einen fest', 'info'); return; }
  restore(s.id);
}
async function restore(id) {
  try {
    await api('emu/state', { action: 'restore', id });
    lastRestored = id;
    markActive();
    const s = states.find((x) => x.id === id);
    toast('Zurück bei „' + (s ? s.name : id) + '“');
    stageBox.focus();
  } catch (e) { fail(e, 'Wiederherstellen'); }
}
async function loadStates() {
  if (!filmList) return;
  try {
    const r = await api('emu/states');
    states = r.states || [];
    snapCount = states.length;
    renderStates();
  } catch (e) { /* stays as is */ }
}
function renderStates() {
  clear(filmList);
  if (!states.length) {
    filmList.append(h('li', { class: 'film-empty' }, h('span', null, 'Noch keine Zustände. '), h('kbd', null, 'F2'), h('span', null, ' hält den Moment fest, ein Klick springt später sofort dorthin.')));
  }
  states.forEach((s, i) => {
    const nameEl = h('span', { class: 'film-name' }, s.name);
    const li = h('li', { class: 'film-item', dataset: { id: s.id } },
      h('button', { type: 'button', class: 'film-thumb', 'aria-label': `Zustand ${s.name} wiederherstellen`, title: 'Klick: sofort dorthin · Rechtsklick: Menü',
        onclick: () => restore(s.id), oncontextmenu: (ev) => { ev.preventDefault(); stateMenu(ev.clientX, ev.clientY, s, nameEl); },
        onkeydown: (ev) => { if (ev.key === 'ContextMenu' || (ev.shiftKey && ev.key === 'F10')) { ev.preventDefault(); const r = ev.currentTarget.getBoundingClientRect(); stateMenu(r.left, r.bottom, s, nameEl); } } },
      h('img', { src: imgUrl('emu/thumb/' + s.id), alt: '', width: '120', height: '80', loading: 'lazy', decoding: 'async' }),
      h('span', { class: 'film-idx mono' }, String(i + 1).padStart(2, '0'))),
      h('div', { class: 'film-meta' }, nameEl,
        h('button', { type: 'button', class: 'btn btn-icon btn-xs btn-ghost', 'aria-label': 'Menü für ' + s.name,
          onclick: (ev) => { const r = ev.currentTarget.getBoundingClientRect(); stateMenu(r.left, r.bottom + 4, s, nameEl); } }, icon('more'))),
      h('span', { class: 'film-frame mono tnum', title: 'festgehalten ' + timeOf(s.created) }, 'Bild ' + num(s.frame)));
    filmList.append(li);
  });
  filmList.append(nowMarker);
  markActive();
  const strip = filmList.parentElement;
  strip.scrollLeft = strip.scrollWidth;
}
function timeOf(t) {
  if (!t) return '';
  const d = new Date(t * 1000);
  return d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}
function markActive() {
  for (const li of $$('.film-item', filmList)) li.classList.toggle('active', Number(li.dataset.id) === lastRestored);
}
function stateMenu(x, y, s, nameEl) {
  popupMenu(x, y, [
    { label: 'Wiederherstellen', icon: 'rewind', run: () => restore(s.id) },
    { label: 'Umbenennen', icon: 'edit', run: () => rename(s, nameEl) },
    { label: 'Als Datei sichern', icon: 'export', run: () => exportState(s) },
    '-',
    { label: 'Aus Liste nehmen', icon: 'close', danger: true, run: () => forget(s) },
  ]);
}
function rename(s, nameEl) {
  const input = h('input', { class: 'input input-xs', value: s.name, maxlength: '60', 'aria-label': 'Neuer Name' });
  nameEl.replaceWith(input);
  input.focus(); input.select();
  let done = false;
  const finish = async (save) => {
    if (done) return; done = true;
    const v = input.value.trim();
    if (save && v && v !== s.name) {
      try { await api('emu/state', { action: 'rename', id: s.id, name: v }); s.name = v; } catch (e) { fail(e); }
    }
    renderStates();
  };
  input.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') finish(true); if (ev.key === 'Escape') finish(false); ev.stopPropagation(); });
  input.addEventListener('blur', () => finish(true));
}
async function exportState(s) {
  try { const r = await api('emu/state', { action: 'export', id: s.id }); toast(r.path, 'ok', { title: 'Zustand als Datei gesichert', mono: true }); } catch (e) { fail(e, 'Export'); }
}
async function forget(s) {
  try { await api('emu/state', { action: 'forget', id: s.id }); await loadStates(); toast('„' + s.name + '“ aus der Liste genommen (keine Datei gelöscht)'); } catch (e) { fail(e); }
}
async function importState() {
  try {
    const r = await api('dialog', { kind: 'save', start: '' });
    if (!r.path) return;
    if (!/\.(ss\d|state|mgbastate)$/i.test(r.path)) {
      await api('saves/hop', { path: r.path });
      toast(baseName(r.path), 'ok', { title: 'Spielstand übernommen' });
    } else {
      await api('emu/state', { action: 'import', path: r.path });
      await loadStates();
      toast(baseName(r.path), 'ok', { title: 'Zustand geladen' });
    }
    emit('refresh-status');
  } catch (e) { fail(e, 'Laden'); }
}

/* rewind */
function ticks(rs) {
  const t = $('.rewind-ticks', film);
  const n = Math.floor(rs / 10);
  if (t.childElementCount === n) return;
  clear(t);
  for (let i = 1; i <= n; i++) {
    const s = h('span', { class: i % 6 === 0 ? 'major' : '' });
    s.style.left = (100 - (i * 10 / rs) * 100) + '%';
    t.append(s);
  }
}
function rewindPreview() {
  const v = Number(rewindInput.max) - Number(rewindInput.value);
  rewindOut.textContent = v > 0 ? '−' + fmtSec(v) + ' s' : '0,0 s';
  film.classList.toggle('scrubbing', v > 0);
}
async function rewindCommit() {
  const v = Number(rewindInput.max) - Number(rewindInput.value);
  film.classList.remove('scrubbing');
  rewindInput.value = rewindInput.max;
  rewindOut.textContent = '0,0 s';
  if (v <= 0) return;
  try { await api('emu/state', { action: 'rewind', seconds: v }); toast(fmtSec(v) + ' s zurückgespult'); stageBox.focus(); } catch (e) { fail(e, 'Rückspulen'); }
}
// The slider reads left = oldest, right = now, like a timeline. Keep it parked at "now".
on('status', () => { if (rewindInput && document.activeElement !== rewindInput && !film.classList.contains('scrubbing')) rewindInput.value = rewindInput.max; });
