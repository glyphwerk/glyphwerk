// Glyphwerk Studio – shell: routing, status polling, top bar, ROM menu, empty state, command palette.
import { api, h, $, $$, clear, icon, hydrateIcons, toast, fail, state, emit, on, popupMenu, closeMenu, baseName, num, go } from './js/core.js';
import * as play from './js/play.js';
import * as items from './js/items.js';
import * as texts from './js/texts.js';
import * as trainers from './js/trainers.js';
import * as world from './js/world.js';
import * as gfx from './js/gfx.js';
import * as check from './js/check.js';
import * as profiles from './js/profiles.js';
import * as werkstatt from './js/werkstatt.js';
import { openPalette } from './js/palette.js';

const VIEWS = { spielen: play, dinge: items, texte: texts, werkstatt, trainer: trainers, welt: world, grafik: gfx, pruefen: check, profile: profiles };
const NEEDS_ROM = new Set(['dinge', 'texte', 'werkstatt', 'trainer', 'welt', 'grafik', 'pruefen']);
const mounted = new Set();
let current = null;

/* ------------------------------------------------------------------ routing */
function parseHash() {
  const raw = decodeURIComponent(location.hash.slice(1) || 'spielen');
  const [v, q] = raw.split('?');
  return { view: VIEWS[v] ? v : 'spielen', params: new URLSearchParams(q || '') };
}

function route() {
  const r = parseHash();
  state.route = r;
  const st = state.status;
  for (const a of $$('.segments a')) {
    const on = a.dataset.view === r.view;
    a.classList.toggle('on', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  let target = r.view;
  const noRom = !st || !st.rom;
  const noEmu = !st || !st.emu || !st.emu.loaded;
  if (st && ((NEEDS_ROM.has(r.view) && noRom) || (r.view === 'spielen' && noEmu))) target = 'leer';
  for (const s of $$('main > .view')) s.hidden = s.dataset.view !== target;
  if (current && current !== target && VIEWS[current]?.hide) VIEWS[current].hide();
  if (target === 'leer') { renderEmpty(r.view); current = 'leer'; return; }
  const mod = VIEWS[target];
  const el = $('#view-' + target);
  if (!mounted.has(target)) { mounted.add(target); mod.mount(el); }
  mod.show && mod.show(r.params);
  current = target;
  document.title = 'Glyphwerk Studio · ' + $(`.segments a[data-view="${r.view}"]`).textContent;
}
window.addEventListener('hashchange', route);

/* ------------------------------------------------------------------ status */
let lastKey = '';
async function poll() {
  try {
    const st = await api('status');
    const before = state.status;
    state.status = st;
    document.body.classList.remove('offline');
    renderTop(st);
    emit('status', st);
    const key = [st.rom?.crc32, st.emu?.loaded, st.mgba, st.profile?.id, (st.profile?.sprachprofile || []).length].join('|');
    if (!before || key !== lastKey) {
      const romChanged = before && before.rom?.crc32 !== st.rom?.crc32;
      lastKey = key;
      if (romChanged) { state.cheats = null; state.items = null; state.trainers = null; emit('rom-changed', st); }
      if (before) emit('context-changed', st);
      route();
    }
  } catch (e) {
    document.body.classList.add('offline');
    if (e.status === 403) {
      // the studio was restarted: this page still carries the old session token
      const ban = $('#emu-error');
      ban.hidden = false;
      clear(ban).append(icon('warn'), h('span', null, 'Das Studio wurde neu gestartet. '),
        h('button', { type: 'button', class: 'btn btn-xs', onclick: () => location.reload() }, 'Seite neu laden'));
    }
    $('#rom-name').textContent = e.status === 403 ? 'Sitzung abgelaufen' : 'Server nicht erreichbar';
    $('#rom-meta').textContent = '';
    $('#rom-dot').className = 'dot dot-err';
  }
}

function renderTop(st) {
  const emu = st.emu || {};
  const rom = st.rom;
  $('#rom-name').textContent = rom ? rom.name : 'Keine ROM';
  const prof = st.profile ? st.profile.name + (st.language?.sprache ? ' · ' + st.language.sprache.toUpperCase() : '') : rom ? 'ohne Profil' : '';
  // the profile part drops first when the bar gets narrow; the full line stays in the tooltip
  clear($('#rom-meta')).append(rom ? h('span', { class: 'rom-crc' }, rom.crc32.toUpperCase()) : null,
    prof ? h('span', { class: 'rom-prof' }, prof) : null);
  $('#rom-pill').title = rom ? `${rom.name}\nCRC ${rom.crc32.toUpperCase()} · ${rom.code}\nProfil: ${prof}` : 'ROM öffnen';
  const running = emu.loaded && !emu.paused;
  $('#rom-dot').className = 'dot ' + (emu.error ? 'dot-warn' : running ? 'dot-on' : emu.loaded ? 'dot-paused' : 'dot-off');
  $('#rom-dot').title = emu.error ? 'Emulator meldet einen Fehler' : running ? `Emulator läuft · ${num(emu.fps)} B/s` : emu.loaded ? 'Pausiert' : 'Emulator aus';
  const pb = $('#top-pause');
  pb.disabled = !emu.loaded;
  clear(pb).append(icon(emu.paused ? 'play' : 'pause'));
  pb.setAttribute('aria-label', emu.paused ? 'Weiter' : 'Pause');
  pb.title = emu.paused ? 'Weiter' : 'Pause';
  pb.classList.toggle('is-paused', !!emu.paused);
  const ban = $('#emu-error');
  if (emu.error) { ban.hidden = false; clear(ban).append(icon('warn'), h('span', null, emu.error)); }
  else ban.hidden = true;
}

/* ------------------------------------------------------------------ ROM handling */
export async function openRomDialog() {
  try {
    toast('Dateidialog ist offen …', 'info', { ms: 2500 });
    const r = await api('dialog', { kind: 'rom', start: state.status?.rom?.file ? state.status.rom.file.replace(/[\\/][^\\/]*$/, '') : '' });
    if (r && r.path) await openRom(r.path);
  } catch (e) { fail(e, 'ROM öffnen'); }
}
export async function openRom(path) {
  try {
    toast('Öffne ' + baseName(path) + ' …', 'info', { ms: 2000 });
    await api('rom/open', { path });
    await poll();
    toast(baseName(path) + ' geöffnet');
  } catch (e) { fail(e, 'ROM öffnen'); }
}

function romMenu() {
  const btn = $('#rom-pill');
  const r = btn.getBoundingClientRect();
  const st = state.status || {};
  const recent = (st.recent?.roms || []).filter((p) => p !== st.rom?.file).slice(0, 8);
  const items = [{ label: 'ROM öffnen …', icon: 'folder', run: openRomDialog }];
  if (recent.length) items.push('-');
  for (const p of recent) items.push({ label: baseName(p), icon: 'rom', run: () => openRom(p) });
  if (st.rom) {
    items.push('-');
    items.push({ label: 'Profil ansehen', icon: 'user', run: () => go('profile') });
  }
  btn.setAttribute('aria-expanded', 'true');
  const m = popupMenu(r.right - 300, r.bottom + 6, items);
  m.style.minWidth = '300px';
  if (st.rom) m.prepend(h('div', { class: 'menu-head' },
    h('div', { class: 'menu-head-title' }, st.rom.title || st.rom.name),
    h('div', { class: 'mono menu-head-path' }, st.rom.file),
    h('div', { class: 'mono menu-head-meta' }, `CRC ${st.rom.crc32.toUpperCase()} · ${st.rom.code} · ${num(st.rom.size)} Byte`)));
  const obs = new MutationObserver(() => { if (!m.isConnected) { btn.setAttribute('aria-expanded', 'false'); obs.disconnect(); } });
  obs.observe(document.body, { childList: true });
}

/* ------------------------------------------------------------------ empty state */
function renderEmpty(wanted) {
  const el = clear($('#view-leer'));
  const st = state.status || {};
  const recent = st.recent?.roms || [];
  const label = $(`.segments a[data-view="${wanted}"]`)?.textContent || '';
  const romLoadedNoEmu = st.rom && wanted === 'spielen';
  el.append(h('div', { class: 'empty-stage' },
    h('div', { class: 'empty-card' },
      h('svg', { class: 'empty-glyph', viewBox: '0 0 16 16', 'aria-hidden': 'true', html: '<rect x="1" y="1" width="9" height="4"/><rect x="1" y="5" width="4" height="10"/><rect x="5" y="11" width="10" height="4"/><rect x="11" y="7" width="4" height="4" class="glyph-accent"/>' }),
      h('h1', null, romLoadedNoEmu ? 'Emulator nicht bereit' : 'Keine ROM geladen'),
      h('p', { class: 'muted' }, romLoadedNoEmu
        ? 'Die ROM ist offen, aber der eingebaute Emulator läuft nicht. Dinge, Texte, Trainer und Grafik funktionieren trotzdem.'
        : `„${label}“ braucht eine geöffnete GBA-ROM (FireRed-Basis, z. B. CFRU-Hacks).`),
      st.mgba === false ? h('div', { class: 'hint hint-warn' }, icon('warn'), h('div', null, h('strong', null, 'Emulator fehlt. '), h('span', { class: 'mono' }, st.mgba_error || 'mGBA konnte nicht geladen werden.'))) : null,
      h('div', { class: 'empty-actions' },
        romLoadedNoEmu ? h('a', { class: 'btn', href: '#dinge' }, 'Zu den Dingen') : null,
        h('button', { type: 'button', class: 'btn btn-primary', onclick: openRomDialog }, icon('folder'), 'ROM öffnen')),
      recent.length ? h('div', { class: 'recent' },
        h('h2', { class: 'label' }, 'Zuletzt geöffnet'),
        h('ul', null, recent.slice(0, 8).map((p) => h('li', null,
          h('button', { type: 'button', class: 'recent-row', onclick: () => openRom(p) }, icon('rom'),
            h('span', { class: 'recent-name' }, baseName(p)), h('span', { class: 'recent-path mono' }, p)))))) : null)));
}

/* ------------------------------------------------------------------ global keys */
document.addEventListener('keydown', (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && (ev.key === 'k' || ev.key === 'K')) { ev.preventDefault(); openPalette(); return; }
  if (ev.key === 'F2' || ev.key === 'F4') {
    if (!state.status?.emu?.loaded) return;
    ev.preventDefault();
    if (ev.key === 'F2') play.snapshot(); else play.restoreLast();
  }
});

/* ------------------------------------------------------------------ boot */
hydrateIcons();
$('#open-palette').addEventListener('click', () => openPalette());
$('#rom-pill').addEventListener('click', (ev) => { ev.stopPropagation(); romMenu(); });
$('#top-pause').addEventListener('click', async () => {
  try { await api('emu/control', { action: 'toggle' }); poll(); } catch (e) { fail(e); }
});
on('refresh-status', () => poll());
on('open-rom', () => openRomDialog());
await poll();
if (!state.status) route();
setInterval(() => { if (!document.hidden) poll(); }, 1000);
