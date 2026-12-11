import { SITZUNG, clear, go, h, imgUrl, modal } from './core.js';

export function openGlyphOCR() {
  const file = h('input', { type: 'file', accept: 'image/png', 'aria-label': 'PNG-Spielbild' });
  const result = h('div', { role: 'status' });
  let serial = 0;
  const capture = h('button', { type: 'button', class: 'btn btn-primary', onclick: async () => {
    try {
      const response = await fetch(imgUrl('emu/screenshot'));
      if (!response.ok) throw new Error('Das Spiel liefert gerade kein Bildschirmfoto.');
      await analyze(await response.blob());
    } catch (error) { result.textContent = error.message; }
  } }, 'Aktuelles Spielbild prüfen');
  file.addEventListener('change', () => { if (file.files.length) analyze(file.files[0]); });
  const dialog = modal({ title: 'Text im Spielbild erkennen', body: h('div', null,
    h('p', null, 'Liest die Dialogbox aus einem nativen oder pixelgenau vergrößerten PNG.'),
    capture, h('label', null, ' PNG wählen ', file), result) });

  async function analyze(blob) {
    const request = ++serial;
    result.textContent = 'Vergleiche Bild und ROM-Schrift …';
    try {
      const bitmap = await createImageBitmap(blob);
      const { width, height } = bitmap;
      try {
        if (width > 960 || height > 640) throw new Error('PNG maximal 960 × 640 Pixel.');
        const canvas = h('canvas', { width, height });
        const ctx = canvas.getContext('2d');
        ctx.drawImage(bitmap, 0, 0);
        const response = await fetch(`/api/gfx/ocr?width=${width}&height=${height}`, {
          method: 'POST', headers: { 'X-Glyphwerk-Token': SITZUNG, 'Content-Type': 'application/octet-stream' },
          body: ctx.getImageData(0, 0, width, height).data,
        });
        const data = await response.json();
        if (request !== serial) return;
        if (!response.ok) throw new Error(data.error);
        clear(result).append(h('p', null, `Maßstab ${data.scale}×`),
          h('pre', null, data.text || 'Kein exakter Glyphentreffer.'),
          h('p', null, data.match === 'dialogue' ? 'Adressen für den ganzen Ausschnitt'
            : data.match === 'line' ? 'Adresskandidaten aus einzelnen Zeilen' : 'Keine passende Textadresse im Katalog.'),
          ...data.addresses.map((address) => h('button', {
            type: 'button', class: 'btn btn-sm', onclick: () => {
              dialog.close();
              go('texte', { q: address });
            },
          }, address)));
      } finally { bitmap.close(); }
    } catch (error) { if (request === serial) result.textContent = error.message; }
  }
}
