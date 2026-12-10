// Profile: hack profiles with their language profiles, notes; create a profile for the loaded ROM.
import { api, h, $, clear, icon, toast, fail, state, on, emit, num, emptyNote, loading, baseName } from './core.js';
import { field } from './sidebar.js';

let root, body;

export function mount(el) {
  root = el;
  body = h('div', { class: 'profiles' });
  root.append(h('div', { class: 'page page-narrow' },
    h('div', { class: 'viewbar' }, h('h1', { class: 'view-title' }, 'Profile'), h('span', { class: 'spacer' })),
    h('p', { class: 'quiet-note' }, icon('shield'), 'Ein Hack-Profil gehört zu einem ROM-Hack und kennt alle seine Sprachfassungen. Es hält das Cheat-Buch, die Spielstand-Ordner und alle Änderungen – nichts davon landet in der ROM, bis du exportierst.'),
    body));
  on('context-changed', () => { if (!root.hidden) load(); });
}

export function show() { load(); }

async function load() {
  if (!body.childElementCount) body.append(loading('Lese Profile …'));
  try {
    const d = await api('profiles');
    render(d.profiles || []);
  } catch (e) { clear(body).append(emptyNote('Profile nicht lesbar', e.message)); }
}

function render(list) {
  const st = state.status || {};
  clear(body);
  const main = h('div', { class: 'profiles-main' });
  if (st.rom && !st.profile) main.append(createForm(st));
  if (!list.length && !st.rom) main.append(emptyNote('Noch keine Profile', 'Öffne eine ROM, dann kannst du hier ein Profil für sie anlegen.'));
  const cur = list.find((p) => p.id === st.profile?.id);
  for (const p of [cur, ...list.filter((x) => x !== cur)].filter(Boolean)) main.append(card(p, st));
  const aside = h('aside', { class: 'profiles-aside' });
  body.append(h('div', { class: 'profiles-grid' }, main, aside));
  renderAside(aside, cur, list, st);
}

async function renderAside(aside, cur, list, st) {
  const stat = (label, value, hint) => h('div', { class: 'stat' }, h('span', { class: 'stat-num tnum' }, value), h('span', { class: 'stat-label' }, label), hint ? h('span', { class: 'stat-hint' }, hint) : null);
  const box = h('div', { class: 'stats' });
  aside.append(
    h('section', { class: 'aside-block' },
      h('h3', { class: 'block-head' }, cur ? 'Im aktiven Profil' : 'Profile'),
      box),
    h('section', { class: 'aside-block' },
      h('h3', { class: 'block-head' }, 'Was ein Profil hält'),
      h('ul', { class: 'files' },
        h('li', null, h('span', { class: 'mono' }, 'profil.json'), h('span', null, 'Name, Basis, Sprachfassungen, Spielstand-Ordner, Notizen')),
        h('li', null, h('span', { class: 'mono' }, 'cheats.json'), h('span', null, 'eigenes Cheat-Buch, auch entfernte Cheats')),
        h('li', null, h('span', { class: 'mono' }, 'edits.json'), h('span', null, 'Änderungen an Items, Preisen, Läden')))),
    h('section', { class: 'aside-block' },
      h('h3', { class: 'block-head' }, 'Speicherort'),
      h('p', { class: 'mono path-text' }, st.home || '–'),
      h('p', { class: 'muted small' }, 'Außerhalb des Projekts, weil Profile auf lokale Dateien zeigen.')));
  if (!cur) {
    box.append(stat('Hack-Profile', num(list.length)), stat('ROM erkannt', st.rom ? 'nein' : '–', st.rom ? 'Für die geladene ROM links ein Profil anlegen.' : ''));
    return;
  }
  box.append(stat('Sprachfassungen', num((cur.sprachprofile || []).length)), stat('Spielstand-Ordner', num((cur.spielstand_ordner || []).length)));
  try {
    const [ed, ch, rm] = await Promise.all([api('edits'), api('cheats'), api('cheats/removed').catch(() => ({ entfernt: [] }))]);
    const own = (ch.cheats || []).filter((c) => !c.eingebaut).length;
    box.append(stat('Änderungen', num((ed.edits || []).length), (ed.edits || []).length ? 'Export unter „Dinge“' : ''),
      stat('eigene Cheats', num(own), (rm.entfernt || []).length ? `${num(rm.entfernt.length)} entfernt, wiederherstellbar` : ''));
  } catch { /* counts are a bonus */ }
}

function createForm(st) {
  const name = h('input', { class: 'input', required: true, value: st.rom.title && st.rom.title !== 'POKEMON FIRE' ? st.rom.title : baseName(st.rom.name).replace(/\.gba$/i, ''), maxlength: '60' });
  const sprache = h('input', { class: 'input', value: 'de', maxlength: '8', placeholder: 'de' });
  const linie = h('input', { class: 'input', placeholder: 'z. B. 2.1.1.1', maxlength: '40' });
  return h('section', { class: 'pcard pcard-new' },
    h('div', { class: 'pcard-head' }, h('div', null, h('div', { class: 'label' }, 'Geladene ROM ohne Profil'), h('h2', null, 'Profil anlegen')),
      h('span', { class: 'mono muted' }, st.rom.name + ' · CRC ' + st.rom.crc32.toUpperCase())),
    h('form', { class: 'form-cols form-cols-3', onsubmit: async (ev) => {
      ev.preventDefault();
      try {
        const p = await api('profiles/create', { name: name.value.trim(), sprache: sprache.value.trim(), linie: linie.value.trim() });
        toast(`Profil „${p.name}“ angelegt`);
        state.cheats = null;
        emit('refresh-status');
        load();
      } catch (e) { fail(e, 'Profil'); }
    } },
    field('Name des Hacks', name), field('Sprache dieser ROM', sprache), field('Linie / Version', linie),
    h('div', { class: 'form-actions span-all' }, h('button', { type: 'submit', class: 'btn btn-primary' }, icon('plus'), 'Profil anlegen'))));
}

function card(p, st) {
  const isCur = st.profile?.id === p.id;
  const notes = h('textarea', { class: 'input', rows: '4', value: p.notizen || '', placeholder: 'Notizen zum Hack: Besonderheiten, offene Punkte, Kontakte …', 'aria-label': 'Notizen zu ' + p.name });
  let saved = p.notizen || '';
  const saveNotes = h('button', { type: 'button', class: 'btn btn-sm', onclick: async () => {
    if (notes.value === saved) { toast('Notizen sind schon gespeichert', 'info'); return; }
    try { await api('profiles/update', { id: p.id, notizen: notes.value }); saved = notes.value; p.notizen = saved; toast('Notizen gespeichert'); sync(); } catch (e) { fail(e); }
  } }, 'Notizen speichern');
  const noteState = h('span', { class: 'note-state' });
  const sync = () => {
    const dirty = notes.value !== saved;
    saveNotes.className = 'btn btn-sm ' + (dirty ? 'btn-primary' : '');
    clear(noteState).append(dirty ? h('span', { class: 'warn-text' }, '● ungespeicherte Änderung') : h('span', { class: 'muted' }, icon('check'), saved ? ' gespeichert' : ' noch keine Notizen'));
  };
  notes.addEventListener('input', sync); sync();
  const langs = p.sprachprofile || [];
  return h('section', { class: 'pcard' + (isCur ? ' current' : '') },
    h('div', { class: 'pcard-head' },
      h('div', null, h('div', { class: 'label' }, isCur ? 'Aktiv für die geladene ROM' : 'Hack-Profil'), h('h2', null, p.name)),
      h('dl', { class: 'kv kv-row' },
        h('dt', null, 'Basis'), h('dd', { class: 'mono' }, p.basis || '–'),
        h('dt', null, 'ID'), h('dd', { class: 'mono' }, p.id),
        p.angelegt ? [h('dt', null, 'angelegt'), h('dd', { class: 'tnum' }, p.angelegt)] : null)),
    h('table', { class: 'grid-table langs' },
      h('thead', null, h('tr', null, h('th', null, 'Sprache'), h('th', null, 'Linie'), h('th', null, 'CRC32'), h('th', null, 'Titel'), h('th', null, 'ROM-Datei'))),
      h('tbody', null, langs.length ? langs.map((l) => h('tr', { class: l.crc32 === st.rom?.crc32 ? 'cur' : '' },
        h('td', null, h('span', { class: 'badge b-grey' }, (l.sprache || '?').toUpperCase()), l.crc32 === st.rom?.crc32 ? h('span', { class: 'badge b-mint' }, 'geladen') : null),
        h('td', null, l.linie || '–'),
        h('td', { class: 'mono' }, (l.crc32 || '').toUpperCase()),
        h('td', { class: 'mono muted' }, (l.titel || '') + (l.code ? ' · ' + l.code : '')),
        h('td', { class: 'mono path', title: l.rom }, l.rom || '–')))
        : h('tr', null, h('td', { colspan: '5', class: 'muted' }, 'Noch keine Sprachprofile.')))),
    addLang(p),
    (p.spielstand_ordner || []).length ? h('div', { class: 'pcard-folders' }, h('span', { class: 'label' }, 'Spielstand-Ordner'),
      p.spielstand_ordner.map((f) => h('span', { class: 'chip chip-static mono', title: f }, icon('folder'), f))) : null,
    h('div', { class: 'field' }, h('label', { class: 'label' }, 'Notizen'), notes, h('div', { class: 'form-actions' }, saveNotes, noteState)));
}

function addLang(p) {
  const wrap = h('div', { class: 'addlang' });
  const openBtn = h('button', { type: 'button', class: 'btn btn-sm btn-ghost', onclick: () => { wrap.replaceChildren(form()); } }, icon('plus'), 'Sprachprofil hinzufügen');
  wrap.append(openBtn);
  const form = () => {
    const sprache = h('input', { class: 'input', placeholder: 'en', maxlength: '8', required: true });
    const linie = h('input', { class: 'input', placeholder: 'z. B. 2.1.1.1', maxlength: '40' });
    const rom = h('input', { class: 'input mono', placeholder: 'leer = die geladene ROM', 'aria-label': 'ROM-Datei' });
    return h('form', { class: 'addlang-form', onsubmit: async (ev) => {
      ev.preventDefault();
      try {
        const body = { id: p.id, sprache: sprache.value.trim(), linie: linie.value.trim() };
        if (rom.value.trim()) body.rom = rom.value.trim();
        await api('profiles/language', body);
        toast('Sprachprofil hinzugefügt');
        emit('refresh-status');
        load();
      } catch (e) { fail(e, 'Sprachprofil'); }
    } },
    field('Sprache', sprache), field('Linie', linie),
    h('div', { class: 'field field-grow' }, h('label', null, 'ROM-Datei'), h('div', { class: 'field-row tight' }, rom,
      h('button', { type: 'button', class: 'btn btn-sm', onclick: async () => { try { const r = await api('dialog', { kind: 'rom', start: '' }); if (r.path) rom.value = r.path; } catch (e) { fail(e); } } }, icon('folder'), 'Wählen …'))),
    h('div', { class: 'form-actions' }, h('button', { type: 'submit', class: 'btn btn-primary btn-sm' }, 'Hinzufügen'),
      h('button', { type: 'button', class: 'btn btn-sm btn-ghost', onclick: () => wrap.replaceChildren(openBtn) }, 'Abbrechen')));
  };
  return wrap;
}
