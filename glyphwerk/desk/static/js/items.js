// Dinge: items (card + table view), shops, pending edits and ROM export.
import { api, h, $, $$, clear, icon, imgUrl, toast, fail, state, on, num, hex, seg, emptyNote, loading, profileHint, debounce } from './core.js';

let root, bar, body, editsLabel, hintBox, tab = 'items', mode = localStorage.getItem('gw.itemMode') || 'karte';
let rows = [], table = null, edits = [], sel = null, shops = null, shopSel = null, search = '', pocket = '';

export function mount(el) {
  root = el;
  editsLabel = h('span', { class: 'edits-count tnum' }, '–');
  bar = h('div', { class: 'viewbar' },
    h('h1', { class: 'view-title' }, 'Dinge'),
    seg([{ value: 'items', label: 'Items' }, { value: 'shops', label: 'Läden' }], tab, (v) => { tab = v; render(); }, 'Ansicht'),
    h('span', { class: 'modeswitch' }, seg([{ value: 'karte', label: 'Karte' }, { value: 'tabelle', label: 'Tabelle' }], mode, (v) => { mode = v; localStorage.setItem('gw.itemMode', v); render(); }, 'Darstellung')),
    h('span', { class: 'spacer' }),
    editsLabel,
    h('button', { type: 'button', class: 'btn btn-primary', onclick: exportRom }, icon('export'), 'ROM exportieren'));
  hintBox = h('div');
  body = h('div', { class: 'dinge-body' });
  root.append(h('div', { class: 'page' }, bar, hintBox, body));
  on('rom-changed', () => { rows = []; shops = null; sel = null; shopSel = null; });
  on('context-changed', () => { if (!root.hidden) load(); });
}

export function show(params) {
  if (params.get('item')) {
    sel = Number(params.get('item'));
    tab = 'items'; mode = 'karte';
    for (const s of bar.querySelectorAll('.seg')) s.set(s.closest('.modeswitch') ? 'karte' : 'items');
  }
  load();
}

async function load() {
  clear(hintBox);
  if (!state.status?.profile) hintBox.append(profileHint('Ansehen geht sofort. Zum Ändern braucht diese ROM ein Hack-Profil – Änderungen liegen dort, die ROM bleibt unberührt.'));
  if (!rows.length) clear(body).append(loading('Lese Item-Tabelle …'));
  try {
    const [it, ed] = await Promise.all([api('items'), api('edits')]);
    table = it.table; rows = it.rows || []; edits = ed.edits || [];
    state.items = rows;
    editsLabel.textContent = edits.length === 1 ? '1 Änderung' : `${num(edits.length)} Änderungen`;
    editsLabel.classList.toggle('has', edits.length > 0);
    if (sel === null && rows.length) sel = rows.find((r) => r.index > 0)?.index ?? rows[0].index;
    render();
  } catch (e) { clear(body).append(emptyNote('Item-Tabelle nicht lesbar', e.message)); }
}

function render() {
  $('.modeswitch', bar).hidden = tab !== 'items';
  clear(body);
  if (!table?.ok && tab === 'items') { body.append(emptyNote('Keine Item-Tabelle gefunden', table?.why || 'Diese ROM hat die Item-Tabelle nicht an einer bekannten Stelle.')); return; }
  if (tab === 'shops') return renderShops();
  if (mode === 'tabelle') return renderTable();
  renderCards();
}

const pockets = () => [...new Set(rows.map((r) => r.pocket).filter((p) => p !== undefined))];
const shown = (r) => r.name_neu ?? r.name;
const price = (r) => r.price_neu ?? r.price;
function filtered() {
  const q = search.trim().toLowerCase();
  return rows.filter((r) => (!pocket || r.pocket === pocket) && (!q || shown(r).toLowerCase().includes(q) || r.name.toLowerCase().includes(q) || String(r.index) === q));
}
function filters(onChange) {
  const s = h('input', { class: 'input', type: 'search', placeholder: 'Item suchen …', value: search, 'aria-label': 'Items suchen',
    oninput: debounce(() => { search = s.value; onChange(); }, 100) });
  const p = h('select', { class: 'input', 'aria-label': 'Tasche', onchange: () => { pocket = p.value; onChange(); } },
    h('option', { value: '' }, 'Alle Taschen'), pockets().map((x) => h('option', { value: x }, x === '0' ? 'ohne Tasche' : x)));
  p.value = pocket;
  return h('div', { class: 'field-row' }, s, p);
}

/* ------------------------------------------------------------------ card view: list + detail */
function renderCards() {
  const list = h('ul', { class: 'itemlist', role: 'listbox', 'aria-label': 'Items' });
  const count = h('div', { class: 'panel-meta' });
  const detail = h('div', { class: 'item-detail' });
  const fill = () => {
    clear(list);
    const fr = filtered();
    count.textContent = `${num(fr.length)} von ${num(rows.length)} · Tabelle bei ${hex(table.offset, 7)}, ${table.stride} Byte je Eintrag`;
    for (const r of fr) {
      const changed = r.name_neu !== undefined || r.price_neu !== undefined;
      list.append(h('li', { role: 'option', 'aria-selected': String(r.index === sel), class: r.index === sel ? 'sel' : '', tabindex: r.index === sel ? '0' : '-1', dataset: { index: r.index },
        onclick: () => pick(r.index), onkeydown: listKeys },
      h('img', { class: 'icon24', src: imgUrl('items/icon/' + r.index), alt: '', width: '24', height: '24', loading: 'lazy', onerror: (ev) => { ev.target.style.visibility = 'hidden'; } }),
      h('span', { class: 'il-idx mono tnum' }, String(r.index).padStart(3, '0')),
      h('span', { class: 'il-name' }, shown(r), changed ? h('span', { class: 'mintdot', title: 'geändert' }) : null),
      h('span', { class: 'il-price mono tnum' + (price(r) ? '' : ' zero'), title: price(r) ? '' : 'nicht käuflich' }, num(price(r)) + ' ₽')));
    }
    if (!fr.length) list.append(h('li', { class: 'empty-li' }, 'Kein Item passt.'));
  };
  const pick = (i) => {
    sel = i;
    for (const li of $$('li[data-index]', list)) { const on = Number(li.dataset.index) === i; li.classList.toggle('sel', on); li.setAttribute('aria-selected', String(on)); li.tabIndex = on ? 0 : -1; }
    renderDetail(detail);
  };
  function listKeys(ev) {
    if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return;
    ev.preventDefault();
    const n = ev.key === 'ArrowDown' ? ev.currentTarget.nextElementSibling : ev.currentTarget.previousElementSibling;
    if (n && n.dataset.index) { pick(Number(n.dataset.index)); n.focus(); n.scrollIntoView({ block: 'nearest' }); }
  }
  fill();
  body.append(h('div', { class: 'split' },
    h('div', { class: 'split-list' }, filters(fill), count, h('div', { class: 'scroll' }, list)),
    detail));
  renderDetail(detail);
  const s = $('li.sel', list);
  if (s) s.scrollIntoView({ block: 'center' });
}

function renderDetail(el) {
  clear(el);
  const r = rows.find((x) => x.index === sel);
  if (!r) { el.append(emptyNote('Kein Item gewählt', 'Links eines auswählen.')); return; }
  const name = h('input', { class: 'input input-lg', value: shown(r), maxlength: '13', 'aria-label': 'Name', spellcheck: 'false' });
  const counter = h('span', { class: 'counter tnum' });
  const upd = () => { counter.textContent = `${name.value.length}/13`; counter.classList.toggle('warn', name.value.length >= 13); };
  name.addEventListener('input', upd); upd();
  const pr = h('input', { class: 'input mono tnum price-input', type: 'text', inputmode: 'numeric', maxlength: '5', autocomplete: 'off', value: String(price(r)), 'aria-label': 'Preis in ₽ (0 bis 65.535)' });
  const half = h('span', { class: 'help' });
  const notSold = h('span', { class: 'badge b-grey' }, 'nicht käuflich');
  const updP = () => {
    pr.value = pr.value.replace(/\D/g, '');
    const v = Number(pr.value) || 0;
    notSold.hidden = v !== 0;
    half.textContent = v ? `Verkauf bringt die Hälfte: ${num(Math.floor(v / 2))} ₽` : 'Preis 0: im Laden nicht käuflich, Verkauf bringt nichts';
  };
  pr.addEventListener('input', updP); updP();
  const save = async () => {
    const jobs = [];
    if (name.value !== shown(r)) jobs.push({ field: 'name', value: name.value });
    const pv = Number(pr.value);
    if (!Number.isInteger(pv) || pv < 0 || pv > 65535) { toast('Preis: ganze Zahl von 0 bis 65.535', 'err'); return; }
    if (pv !== price(r)) jobs.push({ field: 'price', value: pv });
    if (!jobs.length) { toast('Nichts geändert', 'info'); return; }
    try {
      for (const j of jobs) await api('edit', { table: 'items', index: r.index, ...j });
      toast(`${shown(r)}: gespeichert, wirkt sofort im Spiel`);
      await load();
    } catch (e) { fail(e, 'Speichern'); }
  };
  const undo = async (field) => {
    try { await api('edits/undo', { table: 'items', index: r.index, field }); toast('Änderung zurückgenommen'); await load(); } catch (e) { fail(e); }
  };
  const desc = (r.description || '').replace(/\\n|\\l|\\p/g, '\n');
  const pocketName = r.pocket && r.pocket !== '0' ? r.pocket : 'ohne Tasche';
  const shopBox = h('div', { class: 'shop-usage' }, h('span', { class: 'muted' }, 'Suche in den Läden …'));
  const placeBox = h('div', { class: 'place-usage' }, h('span', { class: 'muted' }, 'Suche auf den Karten …'));
  const myEdits = edits.filter((e) => e.table === 'items' && Number(e.index) === r.index);
  el.append(
    h('div', { class: 'item-grid' },
      // left column: picture and facts
      h('aside', { class: 'item-facts' },
        h('div', { class: 'icon-frame' }, h('img', { class: 'icon96', src: imgUrl('items/icon/' + r.index), alt: 'Symbol von ' + r.name, width: '96', height: '96', onerror: (ev) => { ev.target.replaceWith(h('span', { class: 'muted' }, 'kein Bild')); } })),
        h('dl', { class: 'facts' },
          h('dt', null, 'Item-Nr.'), h('dd', { class: 'mono tnum' }, String(r.index).padStart(3, '0')),
          r.id !== r.index ? [h('dt', null, 'ID'), h('dd', { class: 'mono tnum' }, String(r.id))] : null,
          h('dt', null, 'Tasche'), h('dd', null, pocketName),
          h('dt', null, 'Eintrag'), h('dd', { class: 'mono' }, hex(r.offset, 7)),
          h('dt', null, 'Preisfeld'), h('dd', { class: 'mono' }, hex(r.offset + 16, 7)),
          r.hold_effect !== undefined ? [h('dt', null, 'Halte-Effekt'), h('dd', { class: 'mono tnum' }, String(r.hold_effect) + (r.param ? ' · ' + r.param : ''))] : null,
          r.importance !== undefined ? [h('dt', null, 'Schlüssel-Item'), h('dd', null, r.importance ? 'ja' : 'nein')] : null)),
      // right column: what can be changed
      h('div', { class: 'item-main' },
        h('div', { class: 'detail-title' },
          h('div', { class: 'label' }, pocketName),
          h('h2', null, shown(r), (r.name_neu !== undefined || r.price_neu !== undefined) ? h('span', { class: 'badge b-mint head-badge' }, 'geändert') : null)),
        h('form', { class: 'detail-form', onsubmit: (ev) => { ev.preventDefault(); save(); } },
          h('div', { class: 'field' },
            h('div', { class: 'field-label' }, h('label', null, 'Name'), counter),
            name,
            r.name_neu !== undefined ? h('div', { class: 'was' }, 'Original: ', h('span', { class: 'mono' }, r.name), h('button', { type: 'button', class: 'btn btn-xs btn-ghost', onclick: () => undo('name') }, icon('undo'), 'Änderung zurücknehmen')) : h('span', { class: 'help' }, 'Höchstens 13 Zeichen, wie im Spiel.')),
          h('div', { class: 'field' },
            h('div', { class: 'field-label' }, h('label', null, 'Preis'), notSold),
            h('div', { class: 'with-unit price-wrap' }, pr, h('span', { class: 'unit' }, '₽')),
            half,
            r.price_neu !== undefined ? h('div', { class: 'was' }, 'Original: ', h('span', { class: 'mono' }, num(r.price) + ' ₽'), h('button', { type: 'button', class: 'btn btn-xs btn-ghost', onclick: () => undo('price') }, icon('undo'), 'Änderung zurücknehmen')) : null),
          h('div', { class: 'form-actions' }, h('button', { type: 'submit', class: 'btn btn-primary' }, 'Speichern'),
            h('span', { class: 'help' }, 'Wirkt sofort im laufenden Spiel. Die ROM-Datei bleibt unberührt.'))),
        h('section', { class: 'item-block' }, h('h3', { class: 'block-head' }, 'Beschreibung'), h('p', { class: 'gametext' }, desc || '–')),
        h('section', { class: 'item-block' }, h('h3', { class: 'block-head' }, 'In Läden'), shopBox),
        h('section', { class: 'item-block' }, h('h3', { class: 'block-head' }, 'Fundorte und Geschenke'), placeBox),
        h('section', { class: 'item-block' }, h('h3', { class: 'block-head' }, 'Änderungen an diesem Item'),
          myEdits.length ? h('table', { class: 'grid-table compact' },
            h('thead', null, h('tr', null, h('th', null, 'Feld'), h('th', null, 'Original'), h('th', null, 'Neu'), h('th', null, 'Zeit'))),
            h('tbody', null, myEdits.map((e) => h('tr', null,
              h('td', null, e.field === 'price' ? 'Preis' : 'Name'),
              h('td', { class: 'mono muted' }, e.field === 'price' ? num(r.price) + ' ₽' : r.name),
              h('td', { class: 'mono' }, e.field === 'price' ? num(e.value) + ' ₽' : String(e.value)),
              h('td', { class: 'mono tnum muted' }, e.zeit || '–')))))
            : h('p', { class: 'muted small' }, 'Keine. Original wie in der ROM.')))));
  fillShopUsage(shopBox, r.index);
  fillPlaces(placeBox, r.index);
}

const ART = { versteckt: 'versteckt', Fund: 'Itemball', Geschenk: 'Geschenk' };
async function fillPlaces(box, index) {
  try {
    const d = await api('items/herkunft?item=' + index);
    clear(box);
    if (!d.karten_ok) { box.append(h('span', { class: 'muted small' }, 'Karten in dieser ROM nicht gefunden.')); return; }
    const rows = d.orte || [];
    if (!rows.length) { box.append(h('span', { class: 'muted small' }, 'Auf keiner Karte gefunden (Skripte ohne Kartenbezug zählen hier nicht).')); return; }
    box.append(h('table', { class: 'grid-table compact' },
      h('thead', null, h('tr', null, h('th', null, 'Art'), h('th', null, 'Karte'), h('th', null, 'Stelle'), h('th', null, 'Menge'), h('th', null, ''))),
      h('tbody', null, rows.map((o) => h('tr', null,
        h('td', null, ART[o.art] || o.art),
        h('td', null, o.karte || h('span', { class: 'muted' }, 'Skript ' + (o.adr || ''))),
        h('td', { class: 'mono muted' }, o.wo || '–'),
        h('td', { class: 'mono tnum' }, String(o.menge || 1)),
        h('td', null, o.sicher ? null : h('span', { class: 'badge', title: 'Skript liegt nur in der Nähe eines Karten-Ereignisses' }, 'ungefähr')))))));
  } catch (e) { clear(box).append(h('span', { class: 'muted small' }, 'Fundorte nicht lesbar: ' + e.message)); }
}

async function fillShopUsage(box, index) {
  try {
    if (!shops) shops = (await api('shops')).shops || [];
    const hits = shops.map((s, i) => ({ s, i })).filter(({ s }) => {
      const p = edits.find((e) => e.table === 'shops' && Number(e.index) === s.list);
      return (p ? p.value : s.items).map(Number).includes(index);
    });
    clear(box);
    if (!hits.length) { box.append(h('span', { class: 'muted small' }, `In keinem der ${num(shops.length)} gefundenen Läden.`)); return; }
    for (const { s, i } of hits) {
      box.append(h('button', { type: 'button', class: 'chip', title: 'Liste ' + hex(s.list, 7), onclick: () => { shopSel = s.list; tab = 'shops'; bar.querySelector('.seg').set('shops'); render(); } },
        s.ort ? s.ort.karte : 'Laden ' + (i + 1), h('span', { class: 'mono muted' }, hex(s.list, 7))));
    }
  } catch (e) { clear(box).append(h('span', { class: 'muted small' }, 'Läden nicht lesbar: ' + e.message)); }
}

/* ------------------------------------------------------------------ table view */
function renderTable() {
  const tb = h('tbody');
  const count = h('div', { class: 'panel-meta' });
  const fill = () => {
    clear(tb);
    const fr = filtered();
    count.textContent = `${num(fr.length)} von ${num(rows.length)} Items · Preis direkt in der Zeile ändern, Enter speichert`;
    for (const r of fr) {
      const inp = h('input', { class: 'input input-cell mono tnum', type: 'number', min: '0', max: '65535', value: String(price(r)), 'aria-label': 'Preis von ' + shown(r),
        onkeydown: (ev) => { if (ev.key === 'Enter') commit(); if (ev.key === 'Escape') { inp.value = String(price(r)); inp.blur(); } },
        onchange: () => commit() });
      const commit = async () => {
        const v = Number(inp.value);
        if (v === price(r)) return;
        if (!Number.isInteger(v) || v < 0 || v > 65535) { toast('Preis: 0 bis 65.535', 'err'); inp.value = String(price(r)); return; }
        try { await api('edit', { table: 'items', index: r.index, field: 'price', value: v }); r.price_neu = v; toast(`${shown(r)}: ${num(v)} ₽`); tr.classList.add('changed'); refreshEdits(); } catch (e) { fail(e); inp.value = String(price(r)); }
      };
      const changed = r.name_neu !== undefined || r.price_neu !== undefined;
      const tr = h('tr', { class: changed ? 'changed' : '' },
        h('td', { class: 'mono tnum muted' }, String(r.index).padStart(3, '0')),
        h('td', { class: 'td-icon' }, h('img', { class: 'icon24', src: imgUrl('items/icon/' + r.index), alt: '', width: '24', height: '24', loading: 'lazy', onerror: (ev) => { ev.target.style.visibility = 'hidden'; } })),
        h('td', null, h('button', { type: 'button', class: 'linkish', onclick: () => { sel = r.index; mode = 'karte'; localStorage.setItem('gw.itemMode', mode); $('.modeswitch .seg', bar).set('karte'); render(); } }, shown(r)), changed ? h('span', { class: 'mintdot', title: 'geändert' }) : null),
        h('td', { class: 'muted' }, r.pocket === '0' ? '–' : (r.pocket || '–')),
        h('td', { class: 'r' }, h('div', { class: 'with-unit with-unit-sm' }, inp, h('span', { class: 'unit' }, '₽'))),
        h('td', { class: 'mono muted' }, hex(r.offset, 7)));
      tb.append(tr);
    }
  };
  fill();
  body.append(h('div', { class: 'table-page' }, filters(fill), count,
    h('div', { class: 'scroll table-scroll' }, h('table', { class: 'grid-table sticky' },
      h('thead', null, h('tr', null, h('th', null, 'Nr.'), h('th', null, h('span', { class: 'sr' }, 'Symbol')), h('th', null, 'Name'), h('th', null, 'Tasche'), h('th', { class: 'r' }, 'Preis'), h('th', null, 'Offset'))),
      tb))));
}
async function refreshEdits() {
  try { edits = (await api('edits')).edits || []; editsLabel.textContent = edits.length === 1 ? '1 Änderung' : `${num(edits.length)} Änderungen`; editsLabel.classList.toggle('has', edits.length > 0); } catch { /* ignore */ }
}

/* ------------------------------------------------------------------ shops */
async function renderShops() {
  if (!shops) {
    body.append(loading('Suche Läden in den Skripten …'));
    try { shops = (await api('shops')).shops || []; } catch (e) { clear(body).append(emptyNote('Läden nicht lesbar', e.message)); return; }
    clear(body);
  }
  if (!shops.length) { body.append(emptyNote('Keine Läden gefunden', 'In den Skripten dieser ROM gibt es keine erkennbaren pokemart-Befehle.')); return; }
  const nameOf = (id) => { const r = rows.find((x) => x.index === id); return r ? shown(r) : '#' + id; };
  const pending = (s) => edits.find((e) => e.table === 'shops' && Number(e.index) === s.list);
  if (shopSel === null) shopSel = shops[0].list;
  const list = h('ul', { class: 'shoplist', 'aria-label': 'Läden' });
  const detail = h('div', { class: 'shop-detail' });
  shops.forEach((s, i) => {
    const p = pending(s);
    const ids = p ? p.value : s.items;
    list.append(h('li', null, h('button', { type: 'button', class: 'row-btn shop-row' + (s.list === shopSel ? ' sel' : ''), 'aria-pressed': String(s.list === shopSel),
      onclick: () => { shopSel = s.list; render(); } },
    h('div', { class: 'shop-l1' }, h('strong', null, 'Laden ' + (i + 1)), p ? h('span', { class: 'mintdot', title: 'geändert' }) : null, h('span', { class: 'spacer' }), h('span', { class: 'mono tnum muted' }, num(ids.length) + ' Items')),
    h('div', { class: 'shop-l2' }, ids.slice(0, 4).map(nameOf).join(', ') + (ids.length > 4 ? ' …' : '')),
    h('div', { class: 'shop-l3 mono' }, 'Liste ' + hex(s.list, 7) + ' · Skript ' + hex(s.command, 7)))));
  });
  const s = shops.find((x) => x.list === shopSel) || shops[0];
  const p = pending(s);
  let ids = [...(p ? p.value : s.items)].map(Number);
  const ul = h('ol', { class: 'shop-items', 'aria-label': 'Sortiment' });
  let dragFrom = null;
  const draw = () => {
    clear(ul);
    ids.forEach((id, k) => {
      const li = h('li', { draggable: 'true', class: 'shop-item',
        ondragstart: (ev) => { dragFrom = k; li.classList.add('drag'); ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/plain', String(k)); },
        ondragend: () => li.classList.remove('drag'),
        ondragover: (ev) => { ev.preventDefault(); li.classList.add('over'); },
        ondragleave: () => li.classList.remove('over'),
        ondrop: (ev) => { ev.preventDefault(); li.classList.remove('over'); if (dragFrom === null || dragFrom === k) return; const [m] = ids.splice(dragFrom, 1); ids.splice(k, 0, m); dragFrom = null; draw(); } },
      h('span', { class: 'grip', 'aria-hidden': 'true' }, icon('grip')),
      h('span', { class: 'mono tnum muted' }, String(k + 1).padStart(2, '0')),
      h('img', { class: 'icon24', src: imgUrl('items/icon/' + id), alt: '', width: '24', height: '24', loading: 'lazy', onerror: (ev) => { ev.target.style.visibility = 'hidden'; } }),
      h('span', { class: 'si-name' }, nameOf(id)),
      h('span', { class: 'mono tnum muted si-price' }, (() => { const r = rows.find((x) => x.index === id); return r ? num(price(r)) + ' ₽' : ''; })()),
      h('span', { class: 'si-tools' },
        h('button', { type: 'button', class: 'btn btn-icon btn-xs btn-ghost', 'aria-label': nameOf(id) + ' nach oben', disabled: k === 0, onclick: () => { [ids[k - 1], ids[k]] = [ids[k], ids[k - 1]]; draw(); $$('.shop-item', ul)[k - 1]?.querySelector('button')?.focus(); } }, '↑'),
        h('button', { type: 'button', class: 'btn btn-icon btn-xs btn-ghost', 'aria-label': nameOf(id) + ' nach unten', disabled: k === ids.length - 1, onclick: () => { [ids[k + 1], ids[k]] = [ids[k], ids[k + 1]]; draw(); } }, '↓'),
        h('button', { type: 'button', class: 'btn btn-icon btn-xs btn-ghost', 'aria-label': nameOf(id) + ' entfernen', onclick: () => { ids.splice(k, 1); draw(); } }, icon('close'))));
      ul.append(li);
    });
    const free = s.items.length - ids.length;
    if (free > 0) ul.append(h('li', { class: 'shop-free' }, `${free} Platz${free > 1 ? 'e' : ''} frei – ein Laden kann an seinem Platz nicht wachsen.`));
  };
  draw();
  detail.append(
    h('div', { class: 'detail-head' }, h('div', { class: 'detail-title' },
      h('div', { class: 'label' }, 'Sortiment · ziehen zum Umsortieren'),
      h('h2', null, 'Laden ' + (shops.indexOf(s) + 1)),
      h('div', { class: 'mono muted' }, 'Liste ' + hex(s.list, 7) + ' · ' + num(s.items.length) + ' Plätze'))),
    ul,
    h('div', { class: 'form-actions' },
      h('button', { type: 'button', class: 'btn btn-primary', onclick: async () => {
        try { await api('edit', { table: 'shops', list: s.list, value: ids }); toast('Laden gespeichert, wirkt sofort im Spiel'); await load(); } catch (e) { fail(e, 'Laden'); }
      } }, 'Speichern'),
      h('button', { type: 'button', class: 'btn', onclick: () => { ids = [...(p ? p.value : s.items)].map(Number); draw(); } }, 'Verwerfen'),
      p ? h('button', { type: 'button', class: 'btn btn-ghost', onclick: async () => {
        try { await api('edits/undo', { table: 'shops', index: s.list, field: 'items' }); toast('Laden wieder im Original'); await load(); } catch (e) { fail(e); }
      } }, icon('undo'), 'Änderung zurücknehmen') : null));
  body.append(h('div', { class: 'split' }, h('div', { class: 'split-list' }, h('div', { class: 'panel-meta' }, num(shops.length) + ' Läden gefunden'), h('div', { class: 'scroll' }, list)), detail));
}

/* ------------------------------------------------------------------ export */
async function exportRom() {
  try {
    const r = await api('export/rom', null);
    toast(r.path, 'ok', { title: `ROM mit ${num(r.edits)} Änderungen exportiert (Original unberührt)`, mono: true, ms: 8000 });
  } catch (e) { fail(e, 'Export'); }
}
