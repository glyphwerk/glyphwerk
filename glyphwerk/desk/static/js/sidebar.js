// Side panel of "Spielen": save hopping, cheats, RAM search, memory, Spielwerk lanes, live map.
import { api, h, $, $$, clear, icon, imgUrl, toast, fail, state, on, emit, modal, confirmDialog, popupMenu, num, hex, fmtDate, baseName, seg, emptyNote, loading, profileHint, debounce, go } from './core.js';

import { Spur } from './spur.js';
import { Flags } from './flags.js';

const TABS = [
  { id: 'spur', label: 'Spur' },
  { id: 'saves', label: 'Spielstände' },
  { id: 'flags', label: 'Flags' },
  { id: 'cheats', label: 'Cheats' },
  { id: 'ram', label: 'RAM-Suche' },
  { id: 'mem', label: 'Speicher' },
  { id: 'werk', label: 'Spielwerk' },
  { id: 'live', label: 'Live' },
];
let aside, tabBar, panels = {}, current = localStorage.getItem('gw.tab') || 'cheats', visible = false;
const P = {}; // panel modules

export function mount() {
  tabBar = h('div', { class: 'tabs', role: 'tablist', 'aria-label': 'Werkzeuge' });
  const body = h('div', { class: 'side-body' });
  for (const t of TABS) {
    const b = h('button', { type: 'button', role: 'tab', id: 'tab-' + t.id, 'aria-controls': 'panel-' + t.id, class: 'tab', onclick: () => select(t.id),
      onkeydown: (ev) => {
        const i = TABS.findIndex((x) => x.id === t.id);
        if (ev.key === 'ArrowRight' || ev.key === 'ArrowLeft') {
          ev.preventDefault();
          const n = TABS[(i + (ev.key === 'ArrowRight' ? 1 : TABS.length - 1)) % TABS.length];
          select(n.id); $('#tab-' + n.id).focus();
        }
      } }, t.label);
    tabBar.append(b);
    const p = h('div', { class: 'panel', role: 'tabpanel', id: 'panel-' + t.id, 'aria-labelledby': 'tab-' + t.id, hidden: true });
    panels[t.id] = p;
    body.append(p);
  }
  aside = h('aside', { class: 'side', 'aria-label': 'Werkzeuge' }, tabBar, body);
  P.spur = Spur; P.flags = Flags; P.saves = Saves; P.cheats = Cheats; P.ram = Ram; P.mem = Mem; P.werk = Werk; P.live = Live;
  for (const t of TABS) P[t.id].mount(panels[t.id]);
  return aside;
}

export function show(params) {
  visible = true;
  const want = params && params.get('tab');
  if (want && P[want]) current = want;
  if (params && params.get('addr') && current === 'mem') Mem.goto(params.get('addr'));
  select(current);
}
export function hide() { visible = false; for (const k in P) P[k].hide && P[k].hide(); }

export function select(id) {
  if (!P[id]) id = 'cheats';
  const prev = current;
  current = id;
  localStorage.setItem('gw.tab', id);
  for (const t of TABS) {
    const b = $('#tab-' + t.id);
    const on = t.id === id;
    b.setAttribute('aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
    panels[t.id].hidden = !on;
  }
  aside.dataset.tab = id;
  if (prev !== id && P[prev]?.hide) P[prev].hide();
  if (visible) P[id].show && P[id].show();
}

export function openMemory(addr) { go('spielen', { tab: 'mem', addr }); }

/* ================================================================== Spielstände */
const Saves = {
  rows: [], shown: 100, folder: localStorage.getItem('gw.saveFolder') || '', loaded: false,
  mount(el) {
    this.el = el;
    this.path = h('input', { class: 'input mono', placeholder: 'Ordner mit .sav / .ss0 …', value: this.folder, 'aria-label': 'Spielstand-Ordner',
      onkeydown: (ev) => { if (ev.key === 'Enter') this.scan(this.path.value.trim()); } });
    this.recent = h('div', { class: 'chips' });
    this.filter = h('input', { class: 'input', type: 'search', placeholder: 'Filtern: Name, Karte, Ordner …', 'aria-label': 'Spielstände filtern', oninput: debounce(() => { this.shown = 100; this.render(); }, 120) });
    this.all = h('input', { type: 'checkbox', onchange: () => { this.shown = 100; this.render(); } });
    this.meta = h('div', { class: 'panel-meta' });
    this.list = h('ul', { class: 'rows saves', 'aria-label': 'Gefundene Spielstände' });
    el.append(
      h('p', { class: 'quiet-note' }, icon('shield'), 'Ein Klick startet das Spiel mit diesem Stand. Die Datei selbst bleibt unberührt.'),
      h('div', { class: 'field-row' }, this.path,
        h('button', { type: 'button', class: 'btn', onclick: () => this.pick() }, icon('folder'), 'Ordner wählen …')),
      this.recent,
      h('div', { class: 'field-row' }, this.filter, h('label', { class: 'check' }, this.all, 'auch unpassende zeigen')),
      this.meta, this.list);
  },
  show() {
    this.renderRecent();
    if (!this.loaded && this.folder) this.scan(this.folder);
    else if (!this.loaded) this.render();
  },
  renderRecent() {
    const st = state.status || {};
    const set = [...new Set([...(st.profile?.spielstand_ordner || []), ...(st.recent?.ordner || [])])].slice(0, 6);
    clear(this.recent);
    for (const f of set) this.recent.append(h('button', { type: 'button', class: 'chip', title: f, onclick: () => { this.path.value = f; this.scan(f); } }, icon('folder'), baseName(f) || f));
  },
  async pick() {
    try {
      const r = await api('dialog', { kind: 'ordner', start: this.path.value });
      if (r.path) { this.path.value = r.path; this.scan(r.path); }
    } catch (e) { fail(e); }
  },
  async scan(folder) {
    if (!folder) { this.path.focus(); return; }
    clear(this.list).append(loading('Lese Spielstände …'));
    this.meta.textContent = '';
    try {
      const r = await api('saves/scan', { folder });
      this.rows = r.rows || [];
      this.folder = folder; this.loaded = true; this.shown = 100;
      localStorage.setItem('gw.saveFolder', folder);
      this.render();
      emit('refresh-status');
    } catch (e) { clear(this.list).append(emptyNote('Ordner nicht lesbar', e.message)); }
  },
  render() {
    clear(this.list);
    if (!this.loaded) { this.list.append(emptyNote('Noch kein Ordner gelesen', 'Wähle einen Ordner mit Spielständen (.sav) oder mGBA-Zuständen (.ss0 …).')); return; }
    const q = this.filter.value.trim().toLowerCase();
    const all = this.all.checked;
    const hiddenNo = this.rows.filter((r) => r.fits === 'nein').length;
    const rows = this.rows.filter((r) => (all || r.fits !== 'nein') &&
      (!q || [r.player, r.name, r.folder, r.map, r.title].some((v) => v && String(v).toLowerCase().includes(q))));
    this.meta.textContent = `${num(rows.length)} von ${num(this.rows.length)} Dateien` + (!all && hiddenNo ? ` · ${num(hiddenNo)} unpassende ausgeblendet` : '');
    if (!rows.length) { this.list.append(emptyNote('Nichts gefunden', q ? 'Filter lockern.' : 'Keine passenden Spielstände in diesem Ordner.')); return; }
    for (const r of rows.slice(0, this.shown)) this.list.append(this.row(r));
    if (rows.length > this.shown) this.list.append(h('li', { class: 'more' }, h('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: () => { this.shown += 200; this.render(); } }, `${num(rows.length - this.shown)} weitere anzeigen`)));
  },
  row(r) {
    const badge = { genau: ['b-mint', 'passt genau'], ja: ['b-mint-soft', 'passt'], vielleicht: ['b-amber', 'vielleicht'], nein: ['b-grey', 'passt nicht'] }[r.fits] || ['b-grey', r.fits];
    const who = r.kind === 'state' ? (r.title ? 'Zustand · ' + r.title : 'Zustand') : (r.player || 'ohne Namen');
    const bits = [];
    if (r.map) bits.push('Karte ' + r.map);
    if (r.money !== undefined) bits.push(num(r.money) + ' ₽');
    if (r.kind === 'save' && r.checksums_ok !== undefined && r.checksums_ok < 14) bits.push(`${r.checksums_ok}/14 Prüfsummen`);
    return h('li', null, h('button', { type: 'button', class: 'row-btn save-row', title: r.path, onclick: () => this.hop(r) },
      h('div', { class: 'save-l1' }, h('span', { class: 'badge ' + badge[0], title: fitsTitle(r.fits) }, badge[1]),
        h('span', { class: 'save-who' }, who), h('span', { class: 'mono tnum save-time' }, r.play_time || '')),
      h('div', { class: 'save-l2 mono' }, bits.join(' · ')),
      h('div', { class: 'save-l3' }, h('span', { class: 'mono save-file' }, (r.folder && r.folder !== '.' ? r.folder + '\\' : '') + r.name),
        h('span', { class: 'tnum' }, fmtDate(r.mtime)))));
  },
  async hop(r) {
    try {
      await api('saves/hop', { path: r.path });
      toast(r.name, 'ok', { title: 'Spielstand übernommen' });
      emit('refresh-status');
      $('.stage')?.focus();
    } catch (e) { fail(e, 'Spielstand'); }
  },
};
function fitsTitle(f) {
  return { genau: 'Zustand dieser ROM (CRC32 stimmt)', ja: 'Gen-3-Spielstand FireRed/LeafGreen-Familie', vielleicht: 'Gen-3, aber andere Familie oder unbekannt', nein: 'Passt nicht zu dieser ROM' }[f] || '';
}

/* ================================================================== Cheats */
const LEVEL = { sicher: ['b-mint', 'sicher'], vorsicht: ['b-amber', 'vorsicht'], riskant: ['b-red', 'riskant'] };
const Cheats = {
  open: new Set(), werte: {},
  mount(el) {
    this.el = el;
    this.head = h('div', { class: 'panel-actions' },
      h('button', { type: 'button', class: 'btn btn-sm', onclick: () => this.addDialog() }, icon('plus'), 'Cheat hinzufügen'),
      h('button', { type: 'button', class: 'btn btn-sm', onclick: () => this.importDialog() }, icon('import'), 'Importieren'),
      h('span', { class: 'spacer' }),
      this.count = h('span', { class: 'panel-meta' }));
    this.hint = h('div');
    this.list = h('div', { class: 'cheat-groups' });
    this.removedBox = h('div');
    el.append(this.head, this.hint, this.list, this.removedBox);
    on('rom-changed', () => { if (visible && current === 'cheats') this.load(); });
    on('context-changed', () => { if (visible && current === 'cheats') this.load(); });
  },
  show() { this.load(); },
  async load() {
    if (!state.cheats) clear(this.list).append(loading('Lade Cheats …'));
    try {
      state.cheats = await api('cheats');
      this.render();
    } catch (e) { clear(this.list).append(emptyNote('Cheats nicht lesbar', e.message)); }
  },
  render() {
    const d = state.cheats;
    clear(this.hint);
    if (!d.book) this.hint.append(profileHint('Eingebaute Cheats gehen sofort. Eigene Cheats und Importe brauchen ein Hack-Profil.'));
    const on = d.cheats.filter((c) => c.an).length;
    this.count.textContent = `${num(d.cheats.length)} · ${num(on)} an`;
    const groups = new Map();
    for (const c of d.cheats) { const k = c.kategorie || 'Ohne Kategorie'; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(c); }
    const keys = [...groups.keys()].sort((a, b) => (a === 'Entwickler' ? -1 : b === 'Entwickler' ? 1 : a.localeCompare(b, 'de')));
    clear(this.list);
    if (!d.cheats.length) { this.list.append(emptyNote('Keine Cheats', 'Füge einen hinzu oder importiere eine Liste.')); return; }
    for (const k of keys) {
      const cs = groups.get(k);
      this.list.append(h('section', { class: 'cheat-group' },
        h('h3', { class: 'group-head' }, h('span', null, k), h('span', { class: 'mono tnum' }, num(cs.length))),
        h('ul', { class: 'cheats' }, cs.map((c) => this.row(c)))));
    }
    this.renderRemoved();
  },
  row(c) {
    const lv = LEVEL[c.sicherheit] || ['b-grey', c.sicherheit];
    const bad = !!c.fehler;
    const sw = h('input', { type: 'checkbox', role: 'switch', checked: !!c.an, disabled: bad, 'aria-label': c.name + (c.an ? ' ausschalten' : ' einschalten'),
      onchange: () => this.toggle(c, sw) });
    const isOpen = this.open.has(c.id);
    const desc = h('div', { class: 'cheat-desc', hidden: !isOpen },
      c.beschreibung ? h('p', null, c.beschreibung) : h('p', { class: 'muted' }, 'Keine Beschreibung.'),
      h('dl', { class: 'kv' },
        h('dt', null, 'Quelle'), h('dd', null, c.quelle || '–'),
        h('dt', null, 'Format'), h('dd', { class: 'mono' }, (c.format || '–') + ' · ' + num(c.ops_n) + ' Op.'),
        c.code && !c.eingebaut ? [h('dt', null, 'Code'), h('dd', null, h('pre', { class: 'code' }, c.code))] : null));
    const more = h('button', { type: 'button', class: 'btn btn-icon btn-xs btn-ghost cheat-more', 'aria-expanded': String(isOpen), 'aria-label': 'Details zu ' + c.name,
      onclick: () => { const o = desc.hidden; desc.hidden = !o; more.setAttribute('aria-expanded', String(o)); more.classList.toggle('open', o); if (o) this.open.add(c.id); else this.open.delete(c.id); } }, icon('chevron'));
    if (isOpen) more.classList.add('open');
    const actions = !c.eingebaut ? h('button', { type: 'button', class: 'btn btn-icon btn-xs btn-ghost', 'aria-label': 'Aktionen für ' + c.name,
      onclick: (ev) => { const r = ev.currentTarget.getBoundingClientRect(); this.menu(c, r.left - 160, r.bottom + 4); } }, icon('more')) : null;
    const vars = Array.isArray(c.variablen) ? c.variablen : [];
    const vals = this.werte[c.id] || (this.werte[c.id] = {});
    const varBox = vars.length ? h('div', { class: 'cheat-vars' }, vars.map((v) => {
      const inp = h('input', { class: 'input input-xs mono', value: vals[v] || '', maxlength: String(v.length), size: String(Math.max(4, v.length)),
        placeholder: '0'.repeat(Math.max(0, v.length - 2)) + '19', 'aria-label': `Wert für ${v} in ${c.name} (Hex, z. B. 0019)`, spellcheck: 'false', disabled: c.an,
        oninput: () => { vals[v] = inp.value.trim().toUpperCase(); },
        onkeydown: (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); if (!sw.checked) { sw.checked = true; this.toggle(c, sw); } } } });
      return h('label', { class: 'cheat-var' }, h('span', { class: 'mono cheat-var-name' }, v), inp);
    }), h('span', { class: 'help' }, 'Hex, z. B. 0019')) : null;
    return h('li', { class: 'cheat' + (c.an ? ' is-on' : '') + (bad ? ' is-bad' : '') },
      h('label', { class: 'switch', title: bad ? 'Gesperrt: Code nicht lesbar' : '' }, sw, h('span', { class: 'switch-ui', 'aria-hidden': 'true' })),
      h('div', { class: 'cheat-main' },
        h('div', { class: 'cheat-l1' }, h('span', { class: 'cheat-name' }, c.name), vars.length ? h('span', { class: 'badge b-blue', title: 'Vorlage: braucht Werte' }, 'Vorlage') : null, h('span', { class: 'badge ' + lv[0] }, lv[1])),
        varBox,
        h('div', { class: 'cheat-l2' },
          c.eingebaut ? h('span', null, 'eingebaut') : h('span', null, c.quelle || 'eigene'),
          h('span', { class: c.geprueft ? 'ok' : 'muted' }, c.geprueft ? 'geprüft ' + c.geprueft : 'ungeprüft')),
        bad ? h('div', { class: 'cheat-err' }, icon('warn'), h('span', null, c.fehler)) : null,
        desc),
      h('div', { class: 'cheat-tools' }, actions, more));
  },
  async toggle(c, sw, confirm = false) {
    const want = sw.checked;
    const vars = Array.isArray(c.variablen) ? c.variablen : [];
    const body = { id: c.id, on: want, confirm };
    if (want && vars.length) {
      const vals = this.werte[c.id] || {};
      const missing = vars.find((v) => !new RegExp(`^[0-9A-Fa-f]{${v.length}}$`).test(vals[v] || ''));
      if (missing) {
        sw.checked = false;
        toast(`${c.name}: für ${missing} ${missing.length} Hex-Ziffern eintragen, z. B. ${'0019'.padStart(missing.length, '0').slice(-missing.length)}`, 'err');
        sw.closest('.cheat')?.querySelector('.cheat-var input')?.focus();
        return;
      }
      body.werte = Object.fromEntries(vars.map((v) => [v, vals[v].toUpperCase()]));
    }
    try {
      await api('cheats/toggle', body);
      c.an = want;
      toast(`${c.name}: ${want ? 'an' : 'aus'}`);
      this.render();
    } catch (e) {
      sw.checked = !want;
      if (e.status === 428) {
        const ok = await confirmDialog({ title: 'Riskanten Cheat einschalten?', danger: true, ok: 'Trotzdem einschalten',
          text: `„${c.name}“ ist als riskant markiert: er kann den Spielstand beschädigen oder das Spiel abstürzen lassen. Vorher einen Zustand festhalten (F2) ist eine gute Idee.` });
        if (ok) { sw.checked = true; this.toggle(c, sw, true); }
      } else fail(e, c.name);
    }
  },
  menu(c, x, y) {
    const lvl = (s) => ({ label: 'Sicherheit: ' + s, icon: c.sicherheit === s ? 'check' : null, run: () => this.update({ id: c.id, sicherheit: s }) });
    popupMenu(x, y, [
      { label: 'Auf dieser ROM geprüft', icon: 'check', run: () => this.update({ id: c.id, geprueft: true }) },
      '-', lvl('sicher'), lvl('vorsicht'), lvl('riskant'),
      '-', { label: 'Entfernen', icon: 'trash', danger: true, run: () => this.remove(c) },
    ]);
  },
  async remove(c) {
    try {
      await api('cheats/remove', { id: c.id });
      toast(`„${c.name}“ entfernt – unten unter „Entfernte Cheats“ wiederherstellbar`);
      this.load();
    } catch (e) { fail(e, 'Entfernen'); }
  },
  async restore(x) {
    try { await api('cheats/restore', { id: x.id }); toast(`„${x.name || x.id}“ wiederhergestellt`); this.load(); } catch (e) { fail(e, 'Wiederherstellen'); }
  },
  async renderRemoved() {
    clear(this.removedBox);
    if (!state.cheats?.book) return;
    let list = [];
    try { list = (await api('cheats/removed')).entfernt || []; } catch { return; }
    if (!list.length) return;
    this.removedBox.append(h('details', { class: 'removed', open: this.removedOpen, ontoggle: (ev) => { this.removedOpen = ev.currentTarget.open; } },
      h('summary', null, 'Entfernte Cheats ', h('span', { class: 'mono tnum' }, num(list.length))),
      h('ul', { class: 'removed-list' }, list.map((x) => h('li', null,
        h('div', { class: 'removed-main' }, h('span', { class: 'removed-name' }, x.name || x.id),
          h('span', { class: 'muted small' }, [x.kategorie, x.sicherheit, x.entfernt_am || x.entfernt].filter((v) => typeof v === 'string' && v).join(' · '))),
        h('button', { type: 'button', class: 'btn btn-xs', onclick: () => this.restore(x) }, icon('undo'), 'Wiederherstellen'))))));
  },
  async update(body) {
    try { await api('cheats/update', body); toast('Cheat aktualisiert'); this.load(); } catch (e) { fail(e); }
  },
  needBook() {
    if (state.cheats && !state.cheats.book) {
      modal({ title: 'Erst ein Hack-Profil', body: h('p', { class: 'modal-text' }, 'Eigene Cheats werden im Hack-Profil dieser ROM gespeichert. Lege unter „Profile“ eines an – das dauert zehn Sekunden.'),
        actions: [{ label: 'Abbrechen' }, { label: 'Zu den Profilen', kind: 'primary', submit: true, run: () => go('profile') }] });
      return true;
    }
    return false;
  },
  addDialog() {
    if (this.needBook()) return;
    const f = {
      name: h('input', { class: 'input', required: true, maxlength: '80', autofocus: true }),
      code: h('textarea', { class: 'input mono', rows: '6', required: true, placeholder: '82025840 0001\n…' }),
      format: h('select', { class: 'input' }, ['auto', 'raw', 'codebreaker', 'encrypted'].map((v) => h('option', { value: v }, v))),
      beschreibung: h('textarea', { class: 'input', rows: '2' }),
      kategorie: h('input', { class: 'input', value: 'Eigene' }),
      sicherheit: h('select', { class: 'input' }, ['sicher', 'vorsicht', 'riskant'].map((v) => h('option', { value: v, selected: v === 'vorsicht' }, v))),
    };
    modal({ title: 'Cheat hinzufügen', wide: true,
      body: h('div', { class: 'form-grid' },
        field('Name', f.name), field('Code', f.code, 'Eine Zeile je Befehl. Format „auto“ erkennt Rohcode, CodeBreaker und verschlüsselte Codes.'),
        h('div', { class: 'form-cols' }, field('Format', f.format), field('Kategorie', f.kategorie), field('Sicherheit', f.sicherheit)),
        field('Beschreibung', f.beschreibung)),
      actions: [{ label: 'Abbrechen' }, { label: 'Hinzufügen', kind: 'primary', submit: true, run: async () => {
        try {
          const c = await api('cheats/add', { name: f.name.value, code: f.code.value, format: f.format.value, beschreibung: f.beschreibung.value, kategorie: f.kategorie.value || 'Eigene', sicherheit: f.sicherheit.value });
          toast(`„${c.name}“ hinzugefügt` + (c.fehler ? ' – aber nicht lesbar: ' + c.fehler : ''), c.fehler ? 'err' : 'ok');
          this.load();
        } catch (e) { fail(e); return false; }
      } }] });
  },
  importDialog() {
    if (this.needBook()) return;
    let mode = 'text';
    const text = h('textarea', { class: 'input mono', rows: '10', placeholder: 'Cheat-Liste einfügen (Name-Zeile, darunter die Codes) …', autofocus: true });
    const url = h('input', { class: 'input mono', type: 'url', placeholder: 'https://…' });
    const box = h('div', null, text);
    const result = h('div', { class: 'import-result' });
    modal({ title: 'Cheats importieren', wide: true,
      body: h('div', { class: 'form-grid' },
        seg([{ value: 'text', label: 'Text einfügen' }, { value: 'url', label: 'Link einfügen' }], 'text', (v) => { mode = v; clear(box).append(v === 'text' ? text : url); (v === 'text' ? text : url).focus(); }, 'Quelle'),
        box, result),
      actions: [{ label: 'Schließen' }, { label: 'Importieren', kind: 'primary', submit: true, run: async () => {
        clear(result).append(loading('Lese …'));
        try {
          const r = await api('cheats/import', mode === 'text' ? { text: text.value } : { url: url.value.trim() });
          const added = r.added || [], failed = r.failed || [];
          clear(result).append(
            h('p', { class: 'import-sum' }, h('strong', { class: 'ok' }, num(added.length) + ' übernommen'), ', ', h('strong', { class: failed.length ? 'err' : 'muted' }, num(failed.length) + ' nicht lesbar')),
            failed.length ? h('ul', { class: 'import-failed' }, failed.slice(0, 50).map((x) => h('li', null, typeof x === 'string' ? x : (x.name || '') + (x.fehler || x.error ? ' – ' + (x.fehler || x.error) : '')))) : null);
          this.load();
        } catch (e) { clear(result); fail(e, 'Import'); }
        return false;
      } }] });
  },
};
function field(label, input, help) {
  const id = 'f' + Math.random().toString(36).slice(2, 8);
  input.id = id;
  return h('div', { class: 'field' }, h('label', { for: id }, label), input, help ? h('p', { class: 'help' }, help) : null);
}
export { field };

/* ================================================================== RAM-Suche */
const Ram = {
  width: 1, data: null,
  mount(el) {
    this.el = el;
    this.value = h('input', { class: 'input mono', placeholder: 'Wert (dez. oder 0x…)', 'aria-label': 'Vergleichswert', inputmode: 'numeric' });
    const b = (label, how, needs, title) => h('button', { type: 'button', class: 'btn btn-sm', title, onclick: () => this.narrow(how, needs) }, label);
    this.count = h('div', { class: 'bignum tnum' }, '–');
    this.steps = h('ol', { class: 'steps' });
    this.table = h('div', { class: 'ramtable' });
    el.append(
      h('div', { class: 'field-row' }, h('span', { class: 'label' }, 'Breite'),
        seg([{ value: 1, label: '1 Byte' }, { value: 2, label: '2 Byte' }, { value: 4, label: '4 Byte' }], 1, (v) => { this.width = v; }, 'Breite'),
        h('span', { class: 'spacer' }),
        h('button', { type: 'button', class: 'btn btn-primary btn-sm', onclick: () => this.start() }, 'Neue Suche')),
      h('div', { class: 'ram-count' }, this.count, h('div', { class: 'label' }, 'Kandidaten')),
      h('div', { class: 'field-row' }, this.value),
      h('div', { class: 'ram-ops' },
        b('= gleich', 'gleich', true, 'Gleich dem Wert'), b('≠ ungleich', 'ungleich', true, 'Ungleich dem Wert (ohne Wert: ungleich vorher)'),
        b('> größer', 'groesser', false, 'Größer als vorher (oder als der Wert)'), b('< kleiner', 'kleiner', false, 'Kleiner als vorher (oder als der Wert)'),
        b('geändert', 'geaendert', false), b('unverändert', 'unveraendert', false),
        b('+ n', 'plus', true, 'Um den Wert gestiegen'), b('− n', 'minus', true, 'Um den Wert gefallen')),
      h('details', { class: 'steps-box' }, h('summary', null, 'Schrittprotokoll'), this.steps),
      this.table);
    this.render();
  },
  async start() {
    try { this.data = await api('ramsearch', { action: 'start', width: this.width }); this.render(); } catch (e) { fail(e, 'RAM-Suche'); }
  },
  async narrow(how, needs) {
    if (!this.data || !(this.data.steps || []).length) { toast('Erst „Neue Suche“ starten', 'info'); return; }
    const v = this.value.value.trim();
    if (needs && v === '' && how !== 'ungleich') { this.value.focus(); toast('Dafür braucht es einen Wert', 'info'); return; }
    try { this.data = await api('ramsearch', { action: 'narrow', how, value: v === '' ? null : v }); this.render(); } catch (e) { fail(e, 'RAM-Suche'); }
  },
  render() {
    const d = this.data;
    const started = !!(d && (d.steps || []).length);
    const all = started && (d.count === null || d.count === undefined);
    this.count.textContent = !started ? '–' : all ? 'alle' : num(d.count);
    clear(this.steps);
    for (const s of d?.steps || []) this.steps.append(h('li', { class: 'mono' }, s));
    clear(this.table);
    if (!started) { this.table.append(emptyNote('Wert im Spiel suchen', 'Neue Suche starten, im Spiel etwas ändern (z. B. Geld ausgeben), dann eingrenzen.')); return; }
    if (all) { this.table.append(emptyNote('Suche läuft: noch alle Adressen', 'Jetzt im Spiel etwas ändern und mit einem Vergleich eingrenzen, z. B. „geändert“ oder „= gleich“ mit dem neuen Wert.')); return; }
    if (!d.rows.length) { this.table.append(emptyNote('Keine Kandidaten mehr', 'Neue Suche starten.')); return; }
    const w = (d.width || 1) * 2;
    this.table.append(h('table', { class: 'grid-table' },
      h('thead', null, h('tr', null, h('th', null, 'Adresse'), h('th', { class: 'r' }, 'Wert'), h('th', { class: 'r' }, 'Hex'), h('th', null, h('span', { class: 'sr' }, 'Aktionen')))),
      h('tbody', null, d.rows.map((r) => h('tr', null,
        h('td', { class: 'mono' }, r.addr), h('td', { class: 'mono r tnum' }, num(r.value)), h('td', { class: 'mono r muted' }, hex(r.value, w)),
        h('td', { class: 'actions' },
          h('button', { type: 'button', class: 'btn btn-icon btn-xs btn-ghost', title: 'Als Cheat festhalten', 'aria-label': 'Adresse ' + r.addr + ' als Cheat festhalten', onclick: () => this.cheat(r) }, icon('pin')),
          h('button', { type: 'button', class: 'btn btn-icon btn-xs btn-ghost', title: 'Im Speicher ansehen', 'aria-label': 'Adresse ' + r.addr + ' im Speicher ansehen', onclick: () => { select('mem'); Mem.goto(r.addr); } }, icon('eye'))))))),
      d.count > d.rows.length ? h('p', { class: 'panel-meta' }, `Zeige ${num(d.rows.length)} von ${num(d.count)}`) : null);
  },
  async cheat(r) {
    try {
      const c = await api('ramsearch', { action: 'cheat', addr: r.addr, value: String(r.value) });
      toast(`„${c.name}“ als Cheat angelegt (vorsicht, aus)`);
      state.cheats = null;
    } catch (e) { fail(e, 'Festhalten'); }
  },
};

/* ================================================================== Speicher */
const PCS = (() => {
  const m = {};
  m[0x00] = ' ';
  '0123456789'.split('').forEach((c, i) => { m[0xA1 + i] = c; });
  Object.assign(m, { 0xAB: '!', 0xAC: '?', 0xAD: '.', 0xAE: '-', 0xB0: '…', 0xB1: '“', 0xB2: '”', 0xB3: '‘', 0xB4: '’', 0xB5: '♂', 0xB6: '♀', 0xB8: ',', 0xBA: '/', 0x1B: 'é', 0x5C: '(', 0x5D: ')', 0x34: 'L', 0x35: '=', 0x36: ';' });
  'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('').forEach((c, i) => { m[0xBB + i] = c; });
  'abcdefghijklmnopqrstuvwxyz'.split('').forEach((c, i) => { m[0xD5 + i] = c; });
  Object.assign(m, { 0xF1: 'Ä', 0xF2: 'Ö', 0xF3: 'Ü', 0xF4: 'ä', 0xF5: 'ö', 0xF6: 'ü', 0xFF: '¶' });
  return m;
})();
const Mem = {
  addr: 0x02000000, auto: false, timer: null, mode: 'pcs', prev: null, bytes: null,
  mount(el) {
    this.el = el;
    this.input = h('input', { class: 'input mono', value: hex(this.addr), 'aria-label': 'Adresse (hex)', maxlength: '8', onkeydown: (ev) => { if (ev.key === 'Enter') this.goto(this.input.value); } });
    this.autoBox = h('input', { type: 'checkbox', onchange: () => { this.auto = this.autoBox.checked; this.tick(); } });
    this.grid = h('div', { class: 'hex', role: 'grid', 'aria-label': 'Speicher' });
    el.append(
      h('div', { class: 'field-row' }, h('span', { class: 'label' }, 'Adresse'), this.input,
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => this.goto(this.input.value) }, 'Gehe zu'),
        h('button', { type: 'button', class: 'btn btn-icon btn-sm', 'aria-label': 'Vorige 256 Byte', title: '−0x100', onclick: () => this.goto(this.addr - 0x100) }, '‹'),
        h('button', { type: 'button', class: 'btn btn-icon btn-sm', 'aria-label': 'Nächste 256 Byte', title: '+0x100', onclick: () => this.goto(this.addr + 0x100) }, '›')),
      h('div', { class: 'field-row' },
        h('button', { type: 'button', class: 'chip', onclick: () => this.goto(0x02000000) }, 'EWRAM ', h('span', { class: 'mono' }, '02000000')),
        h('button', { type: 'button', class: 'chip', onclick: () => this.goto(0x03000000) }, 'IWRAM ', h('span', { class: 'mono' }, '03000000')),
        h('button', { type: 'button', class: 'chip', title: 'Ziel des Zeigers gSaveBlock1Ptr (03005008)', onclick: () => this.saveBlock() }, 'gSaveBlock1'),
        h('span', { class: 'spacer' }),
        seg([{ value: 'pcs', label: 'PCS' }, { value: 'ascii', label: 'ASCII' }], 'pcs', (v) => { this.mode = v; this.render(); }, 'Zeichenspalte')),
      h('div', { class: 'field-row' }, h('label', { class: 'check' }, this.autoBox, 'alle 500 ms auffrischen'),
        h('span', { class: 'spacer' }), h('span', { class: 'panel-meta' }, 'Klick auf ein Byte: bearbeiten')),
      this.grid);
  },
  show() { this.load(); this.tick(); },
  hide() { clearTimeout(this.timer); this.timer = null; },
  tick() {
    clearTimeout(this.timer);
    if (this.auto && visible && current === 'mem') this.timer = setTimeout(async () => { await this.load(true); this.tick(); }, 500);
  },
  goto(a) {
    let n = typeof a === 'number' ? a : parseInt(String(a).replace(/^0x/i, ''), 16);
    if (!Number.isFinite(n)) { toast('Adresse als Hex angeben, z. B. 02024284', 'err'); return; }
    n = Math.max(0, n & ~0xF) >>> 0;
    this.addr = n; this.prev = null;
    this.input.value = hex(n);
    if (visible && current === 'mem') this.load();
  },
  async saveBlock() {
    try {
      const r = await api(`emu/mem?addr=03005008&len=4`);
      const b = r.hex.match(/../g).map((x) => parseInt(x, 16));
      const p = (b[0] | (b[1] << 8) | (b[2] << 16) | (b[3] << 24)) >>> 0;
      if (!p) { toast('gSaveBlock1Ptr ist noch leer (Titelbildschirm?)', 'info'); return; }
      this.goto(p);
    } catch (e) { fail(e); }
  },
  async load(quiet) {
    if (this.editing) return;
    try {
      const r = await api(`emu/mem?addr=${hex(this.addr)}&len=256`);
      this.prev = quiet ? this.bytes : null;
      this.bytes = r.hex.match(/../g)?.map((x) => parseInt(x, 16)) || [];
      this.render();
    } catch (e) { if (!quiet) { clear(this.grid).append(emptyNote('Nicht lesbar', e.message)); } }
  },
  render() {
    if (!this.bytes || this.editing) return;
    clear(this.grid);
    this.grid.append(h('div', { class: 'hex-row hex-head', 'aria-hidden': 'true' }, h('span', { class: 'hex-addr' }, ''),
      h('span', { class: 'hex-bytes' }, [...Array(16)].map((_, i) => h('span', { class: 'hb' }, i.toString(16).toUpperCase()))), h('span', { class: 'hex-chars' }, this.mode.toUpperCase())));
    for (let r = 0; r < this.bytes.length / 16; r++) {
      const a = this.addr + r * 16;
      const cells = [], chars = [];
      for (let i = 0; i < 16; i++) {
        const k = r * 16 + i, v = this.bytes[k];
        const changed = this.prev && this.prev[k] !== undefined && this.prev[k] !== v;
        cells.push(h('button', { type: 'button', class: 'hb' + (v === 0 ? ' z' : '') + (changed ? ' ch' : ''), 'aria-label': `${hex(a + i)}: ${hex(v, 2)}`, onclick: (ev) => this.edit(ev.currentTarget, a + i, v) }, hex(v, 2)));
        chars.push(this.mode === 'ascii' ? (v >= 32 && v < 127 ? String.fromCharCode(v) : '·') : (PCS[v] ?? '·'));
      }
      this.grid.append(h('div', { class: 'hex-row' }, h('span', { class: 'hex-addr mono' }, hex(a)), h('span', { class: 'hex-bytes mono' }, cells), h('span', { class: 'hex-chars mono' }, chars.join(''))));
    }
  },
  edit(btn, addr, v) {
    this.editing = true;
    const inp = h('input', { class: 'hb-edit mono', value: hex(v, 2), maxlength: '2', 'aria-label': 'Neuer Wert für ' + hex(addr) });
    btn.replaceWith(inp);
    inp.focus(); inp.select();
    let done = false;
    const finish = async (save) => {
      if (done) return; done = true;
      this.editing = false;
      const val = inp.value.trim();
      if (save && /^[0-9a-f]{1,2}$/i.test(val) && parseInt(val, 16) !== v) {
        try { await api('emu/mem', { addr: hex(addr), hex: val.padStart(2, '0') }); toast(`${hex(addr)} ← ${val.toUpperCase().padStart(2, '0')}`); } catch (e) { fail(e); }
      }
      this.load();
    };
    inp.addEventListener('keydown', (ev) => { ev.stopPropagation(); if (ev.key === 'Enter') finish(true); if (ev.key === 'Escape') finish(false); });
    inp.addEventListener('blur', () => finish(true));
  },
};

/* ================================================================== Spielwerk */
const Werk = {
  n: 2, timer: null, skip: new Set(),
  mount(el) {
    this.el = el;
    this.cheatBox = h('div', { class: 'werk-cheats' });
    this.cards = h('div', { class: 'lanes' });
    el.append(
      h('p', { class: 'quiet-note' }, icon('lanes'), 'Startet Kopien des aktuellen Moments im Hintergrund und lässt sie zufällig laufen. Sie sammeln besuchte Karten und gelesene Texte.'),
      h('div', { class: 'field-row' }, h('span', { class: 'label' }, 'Spuren'),
        seg([1, 2, 3, 4].map((v) => ({ value: v, label: String(v) })), this.n, (v) => { this.n = v; }, 'Anzahl Spuren')),
      h('div', { class: 'field-row' },
        h('button', { type: 'button', class: 'btn btn-primary btn-sm', onclick: () => this.start() }, icon('play'), 'Spuren starten'),
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => this.stop() }, icon('stop'), 'Alle stoppen')),
      h('div', { class: 'label sub' }, 'Cheats, die mitgehen'), this.cheatBox, this.cards);
  },
  async show() {
    this.renderCheats();
    if (!state.cheats) { try { state.cheats = await api('cheats'); this.renderCheats(); } catch { /* ignore */ } }
    this.poll();
  },
  hide() { clearTimeout(this.timer); this.timer = null; },
  renderCheats() {
    clear(this.cheatBox);
    const ons = (state.cheats?.cheats || []).filter((c) => c.an);
    if (!ons.length) { this.cheatBox.append(h('p', { class: 'panel-meta' }, 'Keine Cheats eingeschaltet – die Spuren laufen ohne.')); return; }
    for (const c of ons) {
      const cb = h('input', { type: 'checkbox', checked: !this.skip.has(c.id), onchange: () => { if (cb.checked) this.skip.delete(c.id); else this.skip.add(c.id); } });
      this.cheatBox.append(h('label', { class: 'check' }, cb, c.name));
    }
  },
  async start() {
    const ids = (state.cheats?.cheats || []).filter((c) => c.an && !this.skip.has(c.id)).map((c) => c.id);
    try { await api('lanes/start', { n: this.n, cheats: ids }); toast(`${this.n} Spur${this.n > 1 ? 'en' : ''} gestartet`); this.poll(); } catch (e) { fail(e, 'Spielwerk'); }
  },
  async stop() {
    try { await api('lanes/stop', null); toast('Alle Spuren gestoppt'); this.poll(); } catch (e) { fail(e); }
  },
  async poll() {
    clearTimeout(this.timer);
    try { const r = await api('lanes'); this.render(r.lanes || []); } catch (e) { /* quiet */ }
    if (visible && current === 'werk') this.timer = setTimeout(() => this.poll(), 2000);
  },
  render(lanes) {
    clear(this.cards);
    if (!lanes.length) { this.cards.append(emptyNote('Keine Spuren', 'Spuren laufen parallel zum Spiel und stören es nicht.')); return; }
    const t = Date.now();
    for (const l of lanes) {
      const status = l.error ? ['b-red', 'abgestürzt'] : l.running ? ['b-mint', 'läuft'] : ['b-grey', 'gestoppt'];
      this.cards.append(h('article', { class: 'lane' },
        h('img', { class: 'lane-img', src: imgUrl('lanes/bild/' + l.id, { v: t }), alt: 'Spur ' + l.id, width: '120', height: '80' }),
        h('div', { class: 'lane-body' },
          h('div', { class: 'lane-l1' }, h('strong', null, 'Spur ' + l.id), h('span', { class: 'badge ' + status[0] }, status[1])),
          h('div', { class: 'lane-stats mono tnum' }, `${num(l.fps)} B/s · ${num(l.frames)} Bilder · ${num(l.maps)} Karten · ${num(l.texts)} Texte`),
          l.error ? h('div', { class: 'cheat-err' }, icon('warn'), h('span', null, l.error)) : null,
          l.top_maps?.length ? h('div', { class: 'lane-maps mono' }, l.top_maps.map(([m, n]) => h('span', { class: 'chip chip-static' }, `${m} ×${num(n)}`))) : null,
          l.recent_texts?.length ? h('details', { class: 'lane-texts' }, h('summary', null, 'Gelesene Texte (' + l.recent_texts.length + ')'),
            h('ol', null, l.recent_texts.slice().reverse().map((x) => h('li', { class: 'mono' }, typeof x === 'string' ? x : JSON.stringify(x))))) : null)));
    }
  },
};

/* ================================================================== Live */
const Live = {
  timer: null, auto: true,
  mount(el) {
    this.el = el;
    this.autoBox = h('input', { type: 'checkbox', checked: true, onchange: () => { this.auto = this.autoBox.checked; this.tick(); } });
    this.out = h('div', { class: 'live' });
    el.append(h('div', { class: 'field-row' },
      h('button', { type: 'button', class: 'btn btn-sm', onclick: () => this.load() }, icon('refresh'), 'Jetzt lesen'),
      h('label', { class: 'check' }, this.autoBox, 'jede Sekunde'),
      h('span', { class: 'spacer' })), this.out);
  },
  show() { this.load(); this.tick(); },
  hide() { clearTimeout(this.timer); this.timer = null; },
  tick() {
    clearTimeout(this.timer);
    if (this.auto && visible && current === 'live') this.timer = setTimeout(async () => { await this.load(); this.tick(); }, 1000);
  },
  async load() {
    try {
      const d = await api('emu/live');
      clear(this.out);
      if (d.error) { this.out.append(emptyNote(liveError(d.error), d.error)); return; }
      this.out.append(renderObj(d));
    } catch (e) { clear(this.out).append(emptyNote('Nicht lesbar', e.message)); }
  },
};
function liveError(e) {
  if (/gMapHeader|title|Titel/i.test(e)) return 'Noch auf dem Titelbildschirm';
  return 'Keine Kartendaten';
}
function renderObj(d) {
  const scal = [], blocks = [];
  for (const [k, v] of Object.entries(d)) {
    if (Array.isArray(v)) blocks.push(renderArr(k, v));
    else if (v && typeof v === 'object') blocks.push(h('section', { class: 'live-block' }, h('h3', { class: 'group-head' }, h('span', null, k)), renderObj(v)));
    else scal.push(h('dt', null, k), h('dd', { class: 'mono tnum' }, v === null ? '–' : String(v)));
  }
  return h('div', null, scal.length ? h('dl', { class: 'kv kv-live' }, scal) : null, blocks);
}
function renderArr(k, arr) {
  const head = h('h3', { class: 'group-head' }, h('span', null, k), h('span', { class: 'mono tnum' }, num(arr.length)));
  if (!arr.length) return h('section', { class: 'live-block' }, head, h('p', { class: 'panel-meta' }, 'keine'));
  if (typeof arr[0] !== 'object' || arr[0] === null) return h('section', { class: 'live-block' }, head, h('p', { class: 'mono' }, arr.slice(0, 64).join(', ')));
  const cols = [...new Set(arr.slice(0, 20).flatMap((o) => Object.keys(o)))].filter((c) => typeof arr[0][c] !== 'object' || arr[0][c] === null || Array.isArray(arr[0][c])).slice(0, 6);
  return h('section', { class: 'live-block' }, head, h('div', { class: 'table-scroll' }, h('table', { class: 'grid-table' },
    h('thead', null, h('tr', null, cols.map((c) => h('th', null, c)))),
    h('tbody', null, arr.slice(0, 80).map((o) => h('tr', null, cols.map((c) => h('td', { class: 'mono tnum' }, fmtCell(o[c])))))))));
}
function fmtCell(v) { if (v === undefined || v === null) return '–'; if (Array.isArray(v)) return v.join(', '); return String(v); }
