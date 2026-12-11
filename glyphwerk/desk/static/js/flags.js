// "Flags": badges in one click and any story flag by number, for test runs from any point of the game.
// Every change first saves a state, so one click on "Zustände" brings the game back.
import { api, h, clear, icon, emptyNote, toast, fail, num } from './core.js';

async function guard(name) {
  try { await api('emu/state', { action: 'snapshot', name }); } catch (e) { /* the change still works */ }
}

export const Flags = {
  visible: false,
  mount(el) {
    this.el = el;
    this.badges = h('div', { class: 'flag-badges', role: 'group', 'aria-label': 'Orden' });
    this.meta = h('p', { class: 'panel-meta' });
    this.input = h('input', { type: 'text', class: 'input mono', placeholder: '0x0820', 'aria-label': 'Flag-Nummer', spellcheck: 'false',
      onkeydown: (ev) => { if (ev.key === 'Enter') this.lookup(); } });
    this.one = h('div', { class: 'flag-one' });
    el.append(
      h('p', { class: 'panel-meta' }, 'Orden und Story-Flags im laufenden Spiel setzen, etwa um eine Arena ohne die Vorgeschichte zu testen. Vor jeder Änderung legt das Studio einen Zustand an.'),
      h('h3', { class: 'group-head' }, h('span', null, 'Orden')),
      this.badges,
      h('div', { class: 'field-row' },
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => this.allBadges(true) }, 'Alle acht'),
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => this.allBadges(false) }, 'Keine')),
      h('h3', { class: 'group-head' }, h('span', null, 'Einzelnes Flag')),
      h('div', { class: 'field-row' }, this.input,
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => this.lookup() }, 'Lesen')),
      this.one, this.meta);
  },
  show() { this.visible = true; this.load(); },
  hide() { this.visible = false; },
  async load() {
    clear(this.badges);
    try {
      const d = await api('flags');
      this.data = d;
      for (const b of d.orden) {
        this.badges.append(h('button', { type: 'button', class: 'flag-badge' + (b.an ? ' on' : ''), 'aria-pressed': String(b.an),
          title: `Flag ${b.flag}`, onclick: () => this.set([b.flag], !b.an, `Orden ${b.nr} ${b.an ? 'aus' : 'an'}`) },
          h('span', { class: 'flag-badge-n' }, String(b.nr)), b.an ? icon('check') : null));
      }
      this.meta.textContent = `${num(d.gesetzt)} von ${num(d.anzahl)} Flags gesetzt · ${d.layout}`;
    } catch (e) {
      this.badges.append(emptyNote('Flags nicht lesbar', e.message));
    }
  },
  bit(flag) {
    const f = Number(flag);
    const byte = parseInt(this.data.hex.substr((f >> 3) * 2, 2), 16);
    return Boolean((byte >> (f & 7)) & 1);
  },
  async lookup() {
    clear(this.one);
    const v = this.input.value.trim();
    const f = Number(v.startsWith('0x') || v.startsWith('0X') ? v : '0x' + v);
    if (!Number.isInteger(f) || f < 0 || !this.data || f >= this.data.anzahl) { this.one.append(h('p', { class: 'quiet' }, 'Keine gültige Flag-Nummer.')); return; }
    await this.load();
    const on = this.bit(f);
    const hexf = '0x' + f.toString(16).toUpperCase().padStart(4, '0');
    this.one.append(h('div', { class: 'flag-row' },
      h('span', { class: 'mono' }, hexf),
      h('span', { class: 'badge ' + (on ? 'b-mint' : 'b-grey') }, on ? 'gesetzt' : 'nicht gesetzt'),
      h('span', { class: 'spacer' }),
      h('button', { type: 'button', class: 'btn btn-sm', onclick: async () => { await this.set([hexf], !on, `Flag ${hexf} ${on ? 'aus' : 'an'}`); this.lookup(); } }, on ? 'Löschen' : 'Setzen')));
  },
  async allBadges(on) {
    await this.set(this.data.orden.map((b) => b.flag), on, on ? 'alle Orden an' : 'alle Orden aus');
  },
  async set(flags, an, label) {
    try {
      await guard('vor ' + label);
      await api('flags', { flags, an });
      toast(label + ' · Zustand davor gesichert');
      await this.load();
    } catch (e) { fail(e); }
  },
};
