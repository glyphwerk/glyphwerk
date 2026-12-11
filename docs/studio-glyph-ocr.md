# Text aus einem Spielbild

Im Studio unter **Grafik → Text im Spielbild** das aktuelle Spielbild prüfen oder eine PNG-Datei auswählen. Das Bild muss den vollständigen nativen GBA-Ausschnitt 240 × 160 Pixel zeigen. Faktor 2×, 3× und 4× funktionieren bei pixelgenauer Skalierung.

Der Abgleich nutzt den erkannten FireRed-Dialogfont der geladenen ROM. Studio sucht in der unteren Dialogbox nach exakten Glyphen und zeigt passende Textadressen. Mehrere Adressen sind Kandidaten. Andere Schriften, Schilder aus Kartenkacheln und geglättete Bilder liegen außerhalb dieses Verfahrens.

`POST /api/gfx/ocr?width=240&height=160` akzeptiert RGBA8-Pixel ohne zusätzlichen Header, wie vom Browser-Canvas erzeugt. Optional setzt `region=links,oben,rechts,unten` die Suchregion in nativen Pixelkoordinaten.
