# Review-Werkstatt ohne Installation

Zehn Karten pro Runde, zwei Urteile (`ok` / `fix`), kein Konto, kein Server.
Die Seite ist reines HTML/CSS/JS und wird aus drei Teilen gebaut:

| Datei | Rolle |
| --- | --- |
| `index.html` | Gerüst und Styles |
| `review.js` | Logik; exportiert die reinen Funktionen für den Selbsttest |
| `cards.json` | Spieltext-Karten, **nicht** im Repo (`.gitignore`) |

## Zwei Betriebsarten

1. **Mit Server** (`cd web/review && python -m http.server`): `review.js` lädt
   `cards.json` per `fetch`. Ohne `cards.json` fällt die Seite auf
   `demo-cards.json` zurück, das nur erfundene Sätze enthält.
2. **Ohne Server, per Doppelklick** — dafür ist `build-standalone.mjs` da:

   ```sh
   node web/review/build-standalone.mjs cards.json review.html
   node web/review/build-standalone.mjs --demo demo.html
   ```

   Das Ergebnis ist **eine** HTML-Datei: Karten-Payload und Modul-Quelltext
   stehen inline, `globalThis.__GLYPHWERK_CARDS__` wird vor dem Modul gesetzt,
   deshalb wird nie ein `fetch` versucht und `file://` funktioniert. Diese
   Datei enthält Spieltext und gehört nicht ins Repo.

## Warum nicht einfach `file://` mit `review.js`?

ES-Module und `fetch` sind an `http(s)` gebunden; `file://` blockiert beides.
Der Standalone-Build umgeht das, ohne die Server-Variante zu ändern.

## Selbsttest

```sh
node web/review/review.test.mjs
```

Prüft unter anderem, dass der Payload vor dem Modul steht, dass `</script>`
aus Kartendaten nicht ausbrechen kann und dass die Demo-Karten das Präfix
`demo.` tragen. Erfundene Sätze, kein Spieltext.

Die zwölf Demo-Karten decken die Formen ab, die die Seite unterscheiden muss:
`\n` und `\l` als Zeilenwechsel, `\p` als neue Seite, `[left]`/`[right]` und
`{#0001}`-Tags, `{POKEMON}`-Platzhalter, kurze Kampfzeilen und ein Satz, den
das Spiel selbst umbricht. Damit zeigt die Seite eine ganze Runde, ohne dass
ein Kartenpaket oder eine ROM nötig ist.
