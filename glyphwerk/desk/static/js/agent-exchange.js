import { SITZUNG, api, clear, h, imgUrl, modal, toast } from './core.js';

export function openAgentExchange(refresh, preview) {
  const zip = h('input', { type: 'file', accept: '.zip,application/zip', 'aria-label': 'Vorschlags-ZIP' });
  const status = h('p', { role: 'status' });
  const list = h('div');

  async function load() {
    try {
      const { pending } = await api('agent/review');
      clear(list);
      if (!pending.length) list.append(h('p', null, 'Keine Vorschläge zur Freigabe.'));
      for (const draft of pending) {
        const accept = h('button', { type: 'button', class: 'btn btn-primary',
          onclick: () => decide(true) }, 'Übernehmen');
        const reject = h('button', { type: 'button', class: 'btn', onclick: () => decide(false) }, 'Verwerfen');
        async function decide(approve) {
          accept.disabled = reject.disabled = true;
          try {
            await api('agent/decide', { id: draft.id, approve });
            toast(approve ? 'Vorschlag übernommen' : 'Vorschlag verworfen');
            refresh();
            await load();
          } catch (error) {
            status.textContent = error.message;
            accept.disabled = reject.disabled = false;
          }
        }
        list.append(h('section', { class: 'pcard' },
          h('h3', null, draft.address), h('pre', null, draft.diff),
          preview(draft.hex),
          h('p', null, `Zeilenbreiten: ${draft.check.zeilen.join(' / ')} px`),
          h('div', { class: 'form-actions' }, accept, reject)));
      }
    } catch (error) { status.textContent = error.message; }
  }

  zip.addEventListener('change', async () => {
    const file = zip.files[0];
    if (!file) return;
    zip.disabled = true;
    try {
      const response = await fetch('/api/agent/import', {
        method: 'POST', body: file, headers: { 'X-Glyphwerk-Token': SITZUNG, 'Content-Type': 'application/zip' },
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      status.textContent = `${data.pending.length} Vorschläge zur Freigabe`;
      await load();
    } catch (error) { status.textContent = error.message; }
    finally { zip.value = ''; zip.disabled = false; }
  });
  modal({ title: 'Textaustausch und Freigabe', wide: true, body: h('div', null,
    h('a', { class: 'btn', href: imgUrl('agent/export'), download: 'glyphwerk-texts.zip' }, 'Text-ZIP herunterladen'),
    h('label', null, ' Vorschlags-ZIP einlesen ', zip),
    h('button', { type: 'button', class: 'btn', onclick: load }, 'Aktualisieren'), status, list) });
  load();
}
