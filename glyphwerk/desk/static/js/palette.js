// Strg+K: jump to areas, find items, trainers, cheats, texts and memory addresses.
import { api, h, $, $$, clear, icon, state, emit, go, num } from './core.js';

const AREAS = [
  ['spielen', 'Spielen', 'Emulator, Zustände, Cheats'], ['dinge', 'Dinge', 'Items, Preise, Läden'], ['texte', 'Texte', 'Alle Texte in Spielschrift'],
  ['trainer', 'Trainer', 'Trainer und Teams'], ['grafik', 'Grafik', 'LZ77-Grafiken'], ['pruefen', 'Prüfen', 'Namen gegen PokéAPI'], ['profile', 'Profile', 'Hack- und Sprachprofile'],
];
const TABS = [['saves', 'Spielstände'], ['cheats', 'Cheats'], ['ram', 'RAM-Suche'], ['mem', 'Speicher'], ['werk', 'Spielwerk'], ['live', 'Live']];
let isOpen = false;

async function ensureData() {
  if (!state.status?.rom) return;
  const jobs = [];
  if (!state.items) jobs.push(api('items').then((d) => { state.items = d.rows || []; }).catch(() => {}));
  if (!state.trainers) jobs.push(api('trainers').then((d) => { state.trainers = d.rows || []; }).catch(() => {}));
  if (!state.cheats) jobs.push(api('cheats').then((d) => { state.cheats = d; }).catch(() => {}));
  await Promise.all(jobs);
}

function results(q) {
  const out = [];
  const s = q.trim();
  const l = s.toLowerCase();
  if (/^(0x)?[0-9a-f]{8}$/i.test(s)) {
    const a = s.replace(/^0x/i, '').toUpperCase();
    out.push({ group: 'Adresse', icon: 'memory', label: 'Speicher bei ' + a, hint: 'Speicher-Ansicht', run: () => go('spielen', { tab: 'mem', addr: a }) });
  }
  for (const [v, label, sub] of AREAS) if (!l || label.toLowerCase().includes(l)) out.push({ group: 'Bereiche', icon: 'chevronR', label, hint: sub, run: () => go(v) });
  for (const [t, label] of TABS) if (l && label.toLowerCase().includes(l)) out.push({ group: 'Bereiche', icon: 'chevronR', label: 'Spielen › ' + label, run: () => go('spielen', { tab: t }) });
  if (l.length >= 2) {
    const items = (state.items || []).filter((r) => (r.name_neu ?? r.name).toLowerCase().includes(l)).slice(0, 6);
    for (const r of items) out.push({ group: 'Items', icon: 'layers', label: r.name_neu ?? r.name, hint: (r.price_neu ?? r.price) ? num(r.price_neu ?? r.price) + ' ₽' : '', run: () => go('dinge', { item: r.index }) });
    const tr = (state.trainers || []).filter((r) => r.name.toLowerCase().includes(l)).slice(0, 6);
    for (const r of tr) out.push({ group: 'Trainer', icon: 'user', label: r.name, hint: 'Nr. ' + r.id + ' · ' + r.class_name, run: () => go('trainer', { q: r.name }) });
    const ch = (state.cheats?.cheats || []).filter((c) => c.name.toLowerCase().includes(l)).slice(0, 5);
    for (const c of ch) out.push({ group: 'Cheats', icon: 'bolt', label: c.name, hint: c.an ? 'an' : c.sicherheit, run: () => go('spielen', { tab: 'cheats' }) });
    out.push({ group: 'Texte', icon: 'text', label: `Texte durchsuchen nach „${s}“`, run: () => go('texte', { q: s }) });
  }
  if (!l) out.push({ group: 'Aktionen', icon: 'folder', label: 'ROM öffnen …', run: () => emit('open-rom') });
  return out;
}

export async function openPalette() {
  if (isOpen) return;
  isOpen = true;
  const prev = document.activeElement;
  const input = h('input', { class: 'palette-input', type: 'text', placeholder: 'Bereich, Item, Trainer, Cheat, Text oder Adresse …', 'aria-label': 'Befehlspalette', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'palette-list', autocomplete: 'off', spellcheck: 'false' });
  const list = h('ul', { class: 'palette-list', id: 'palette-list', role: 'listbox' });
  let items = [], idx = 0;
  const close = () => { wrap.remove(); isOpen = false; prev && prev.focus && prev.focus(); };
  const draw = () => {
    items = results(input.value);
    idx = Math.min(idx, Math.max(0, items.length - 1));
    clear(list);
    let g = '';
    items.forEach((it, i) => {
      if (it.group !== g) { g = it.group; list.append(h('li', { class: 'palette-group', role: 'presentation' }, g)); }
      list.append(h('li', { role: 'option', id: 'pal-' + i, class: 'palette-item' + (i === idx ? ' on' : ''), 'aria-selected': String(i === idx),
        onmousemove: () => { if (idx !== i) { idx = i; mark(); } }, onclick: () => { close(); it.run(); } },
      icon(it.icon), h('span', { class: 'palette-label' }, it.label), it.hint ? h('span', { class: 'palette-hint' }, it.hint) : null));
    });
    if (!items.length) list.append(h('li', { class: 'palette-empty' }, 'Nichts gefunden.'));
    mark();
  };
  const mark = () => {
    for (const el of $$('.palette-item', list)) { const on = el.id === 'pal-' + idx; el.classList.toggle('on', on); el.setAttribute('aria-selected', String(on)); }
    input.setAttribute('aria-activedescendant', 'pal-' + idx);
    $('#pal-' + idx, list)?.scrollIntoView({ block: 'nearest' });
  };
  input.addEventListener('input', () => { idx = 0; draw(); });
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowDown') { ev.preventDefault(); idx = Math.min(items.length - 1, idx + 1); mark(); }
    else if (ev.key === 'ArrowUp') { ev.preventDefault(); idx = Math.max(0, idx - 1); mark(); }
    else if (ev.key === 'Enter') { ev.preventDefault(); const it = items[idx]; if (it) { close(); it.run(); } }
    else if (ev.key === 'Escape') { ev.preventDefault(); close(); }
  });
  const wrap = h('div', { class: 'scrim scrim-top', onmousedown: (ev) => { if (ev.target === wrap) close(); } },
    h('div', { class: 'palette', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Befehlspalette' },
      h('div', { class: 'palette-head' }, icon('search'), input, h('kbd', null, 'Esc')),
      list,
      h('div', { class: 'palette-foot' }, h('span', null, h('kbd', null, '↑'), h('kbd', null, '↓'), ' wählen'), h('span', null, h('kbd', null, 'Enter'), ' öffnen'), h('span', null, '8 Hex-Ziffern → Speicher'))));
  $('#layer').append(wrap);
  input.focus();
  draw();
  ensureData().then(() => { if (isOpen) draw(); });
}
