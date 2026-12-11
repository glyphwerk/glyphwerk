// Live text editor: write like a person, the Studio sets the line and box breaks, the game shows it at once.
// "Steuerzeichen zeigen" switches to the game text with \n \l \p for those who want to set breaks themselves.
import { api, h, clear, toast, fail, debounce, modal } from './core.js';
import { gameBox } from './texts.js';

const PLAIN_HINT = 'Einfach schreiben. Eine Leerzeile beginnt eine neue Textbox; Zeilenumbrüche setzt das Studio selbst.';

export async function openTextEditor({ adr, szene = null, bild = null, onDone = null }) {
  let d;
  try { d = await api('text/' + adr); } catch (e) { fail(e); return; }
  const wasRunning = szene !== null || bild !== null;
  if (wasRunning) { try { await api('emu/control', { action: 'pause' }); } catch (e) { /* editor works anyway */ } }
  let expert = localStorage.getItem('gw.expert') === '1';
  let gameText = d.raw;
  const area = h('textarea', { class: 'input te-area', rows: '6', spellcheck: 'true', lang: 'de', 'aria-label': 'Text' });
  const preview = h('div', { class: 'te-preview' });
  const status = h('p', { class: 'te-status', role: 'status' });
  const replayBox = h('input', { type: 'checkbox', checked: wasRunning, disabled: !wasRunning });
  const expertBox = h('input', { type: 'checkbox', checked: expert });
  const hint = h('p', { class: 'panel-meta' });

  const setArea = () => {
    area.value = expert ? gameText : d.text;
    hint.textContent = expert ? 'Expertenmodus: \\n zweite Zeile, \\l weiterscrollen, \\p neue Box. Die Automatik ist aus.' : PLAIN_HINT;
  };
  const refresh = debounce(async () => {
    try {
      const body = expert ? { raw: area.value.replace(/\r?\n/g, '') } : { text: area.value, adr: d.adr };
      const p = await api('text/vorschau', body);
      gameText = p.raw;
      if (!expert) d.text = area.value;
      clear(preview).append(gameBox(p.hex));
      const pr = p.pruefung, probs = [];
      if (pr.nicht_darstellbar.length) probs.push('Zeichen fehlen in der Spielschrift: ' + pr.nicht_darstellbar.join(' '));
      if (pr.zu_breit.length) probs.push('Zeile ' + pr.zu_breit.join(', ') + ' ist zu breit');
      status.textContent = probs.length ? probs.join(' · ') : `${pr.zeilen.length} Zeilen, passt · ${pr.bytes} Bytes`;
      status.classList.toggle('bad', probs.length > 0);
    } catch (e) { status.textContent = e.message; status.classList.add('bad'); }
  }, 180);
  area.addEventListener('input', refresh);
  expertBox.addEventListener('change', () => { expert = expertBox.checked; localStorage.setItem('gw.expert', expert ? '1' : '0'); setArea(); refresh(); });
  setArea();
  refresh();

  const body = h('div', { class: 'te' },
    h('div', { class: 'te-meta' },
      h('span', { class: 'mono quiet' }, d.adr),
      d.bearbeitet ? h('span', { class: 'badge b-mint' }, 'schon bearbeitet') : null,
      d.profil ? null : h('span', { class: 'badge b-amber' }, 'kein Hack-Profil: unter Profile anlegen, sonst kann nichts gespeichert werden')),
    area, hint, preview, status,
    d.original && d.original !== d.text ? h('details', { class: 'te-orig' }, h('summary', null, 'Ursprünglicher Text'), h('p', null, d.original)) : null,
    h('div', { class: 'te-opts' },
      h('label', { class: 'check' }, replayBox, 'Szene danach neu zeigen'),
      h('label', { class: 'check' }, expertBox, 'Steuerzeichen zeigen (Experte)')));

  const resume = async () => { if (wasRunning) { try { await api('emu/control', { action: 'resume' }); } catch (e) { /* ignore */ } } };
  modal({
    title: 'Text im Spiel bearbeiten', wide: true, body,
    onClose: (v) => { if (v !== 'saved') resume(); },
    actions: [
      { label: 'Abbrechen', value: null },
      {
        label: 'Ins Spiel übernehmen', kind: 'primary', submit: true, value: 'saved',
        run: async () => {
          try {
            const r = await api('edit', expert ? { table: 'texts', adr: d.adr, raw: area.value.replace(/\r?\n/g, '') } : { table: 'texts', adr: d.adr, text: area.value });
            toast(r.umzug ? `Übernommen; der Text war länger und liegt jetzt bei ${r.adresse}` : 'Übernommen');
            await resume();
            if (replayBox.checked) await api('emu/replay', { szene, bild });
            onDone && onDone(r);
            return true;
          } catch (e) { fail(e); return false; }
        },
      },
    ],
  });
  area.focus();
}
