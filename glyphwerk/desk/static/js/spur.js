// "Spur": while you play, the Studio shows which map you are on, which event you just triggered
// and the text the game shows, each with a jump to the place where you edit it.
import { api, h, clear, icon, emptyNote, go, num } from './core.js';
import { openTextEditor } from './texteditor.js';

const ART = {
  text: { label: 'Text', icon: 'text', cls: 'b-mint' },
  skript: { label: 'Skript', icon: 'bolt', cls: 'b-blue' },
  karte: { label: 'Karte', icon: 'map', cls: 'b-amber' },
  flag: { label: 'Flag', icon: 'key', cls: 'b-grey' },
  var: { label: 'Variable', icon: 'key', cls: 'b-grey' },
};

function change(e) {
  if (e.art === 'flag') return h('span', { class: 'spur-change' }, h('span', { class: 'mono' }, e.adr), e.an ? ' gesetzt' : ' gelöscht');
  return h('span', { class: 'spur-change' }, h('span', { class: 'mono' }, e.adr), ` ${e.alt} → `, h('strong', { class: 'mono' }, String(e.neu)));
}

function gameText(s) {
  // \n and \l break the line, \p starts a new box; placeholders stay visible as they are
  const boxes = String(s || '').split('\\p');
  return h('div', { class: 'spur-msg' }, boxes.map((b) => h('p', null,
    b.split(/\\[nl]/).flatMap((line, i) => (i ? [h('br'), line] : [line])))));
}

function ortLine(o) {
  if (!o) return h('p', { class: 'spur-ort quiet' }, 'Ort unbekannt');
  return h('p', { class: 'spur-ort' },
    h('span', null, o.wo),
    h('span', { class: 'quiet' }, ' · ' + o.karte),
    o.sicher ? null : h('span', { class: 'badge b-grey', title: 'Zuordnung geschätzt' }, 'ungefähr'),
    o.auch && o.auch.length ? h('span', { class: 'quiet', title: o.auch.join('\n') }, ` · auch ${o.auch.length}×`) : null);
}

function card(e) {
  const a = ART[e.art] || ART.skript;
  const acts = [];
  if (e.art === 'text') {
    acts.push(h('button', { type: 'button', class: 'chip chip-strong', onclick: () => openTextEditor({ adr: e.adr, szene: e.szene ?? null, bild: e.bild ?? null }) }, icon('edit'), 'Im Spiel bearbeiten'));
    acts.push(h('button', { type: 'button', class: 'chip', onclick: () => go('texte', { q: e.adr.toLowerCase() }) }, icon('text'), 'In Texte'));
  }
  const karte = e.art === 'karte' ? e.id : e.ort ? `${e.ort.group}.${e.ort.num}` : null;
  if (karte) acts.push(h('button', { type: 'button', class: 'chip', onclick: () => go('welt', { karte }) }, icon('map'), 'Karte öffnen'));
  const small = e.art === 'flag' || e.art === 'var';
  if (small) {
    return h('li', { class: 'spur-item spur-' + e.art },
      h('div', { class: 'spur-head' }, h('span', { class: 'badge ' + a.cls }, a.label), change(e),
        e.ort ? h('span', { class: 'quiet', title: e.ort.karte }, '· ' + e.ort.wo) : null,
        h('span', { class: 'spacer' }), h('span', { class: 'mono quiet tnum' }, '#' + num(e.frame))));
  }
  if (e.art !== 'karte') acts.push(h('button', { type: 'button', class: 'chip', title: 'Adresse kopieren', onclick: () => navigator.clipboard?.writeText(e.adr) }, e.adr));
  return h('li', { class: 'spur-item spur-' + e.art },
    h('div', { class: 'spur-head' },
      h('span', { class: 'badge ' + a.cls }, a.label),
      e.art === 'karte' ? h('strong', null, e.karte) : null,
      h('span', { class: 'spacer' }),
      h('span', { class: 'mono quiet tnum', title: 'Bild seit Start der Spur' }, '#' + num(e.frame))),
    e.art === 'text' ? gameText(e.text) : null,
    e.art !== 'karte' ? ortLine(e.ort) : null,
    acts.length ? h('div', { class: 'spur-acts' }, acts) : null);
}

export const Spur = {
  timer: null, seq: -1, visible: false,
  mount(el) {
    this.el = el;
    this.head = h('div', { class: 'spur-now' });
    this.list = h('ol', { class: 'spur-list', 'aria-live': 'polite' });
    el.append(
      h('p', { class: 'panel-meta' }, 'Spiel einfach. Sprichst du jemanden an oder liest ein Schild, steht hier sofort, welcher Text und welches Ereignis das in der ROM ist.'),
      this.head, this.list);
  },
  show() { this.visible = true; this.seq = -1; this.tick(); },
  hide() { this.visible = false; clearTimeout(this.timer); this.timer = null; },
  async tick() {
    clearTimeout(this.timer);
    if (!this.visible) return;
    try { await this.load(); } catch (e) { clear(this.head).append(emptyNote('Spur nicht lesbar', e.message)); }
    this.timer = setTimeout(() => this.tick(), 400);
  },
  async load() {
    const d = await api('spur');
    clear(this.head);
    if (!d.aktiv) { this.head.append(emptyNote('Spur wartet', d.hinweis || 'Starte das Spiel und lade einen Spielstand.')); return; }
    const k = d.karte;
    this.head.append(h('div', { class: 'spur-map' },
      icon('map'),
      h('div', null,
        h('strong', null, k ? k.label : 'Karte unbekannt'),
        h('p', { class: 'quiet mono tnum' }, [d.pos ? `x ${d.pos.x} · y ${d.pos.y}` : '',
          k && k.im_spiel && k.im_spiel !== k.id ? `im Spiel ${k.im_spiel}` : ''].filter(Boolean).join(' · '))),
      h('span', { class: 'spacer' }),
      k ? h('button', { type: 'button', class: 'btn btn-sm', onclick: () => go('welt', { karte: k.id }) }, 'In Welt öffnen') : null));
    if (d.laeuft && d.laeuft.length) {
      this.head.append(h('div', { class: 'spur-running' }, h('span', { class: 'badge b-blue' }, 'läuft'), ortLine(d.laeuft[0].ort)));
    }
    if (d.seq === this.seq) return;
    this.seq = d.seq;
    clear(this.list);
    if (!d.verlauf.length) { this.list.append(h('li', { class: 'quiet' }, 'Noch nichts passiert.')); return; }
    for (const e of d.verlauf) this.list.append(card(e));
  },
};
