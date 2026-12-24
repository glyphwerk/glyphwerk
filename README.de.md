# Glyphwerk (GBA)

**Sicherheitsorientiertes Lokalisierungs-, Versions-Port-, Quality-Gate- und deterministisches QA-Bot-Toolkit für Game-Boy-Advance-Projekte (Gen-3-Engine).**

> **English:** See [README.md](README.md) for the English documentation.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)

---

## Warum Glyphwerk?

Bei großen GBA-Gen-3-Übersetzungen (klassisches FireRed/LeafGreen oder erweiterte CFRU-Projekte) treten Binärfehler auf, die einfache Text-Injektoren übersehen:
- **Zufällige Zeiger-Umbiegungen in LZ77-Grafikströmen oder Kartenrändern** (stille Kachel-Korruption)
- **Tabellenbasis-Literale als Textzeiger verkannt** (`ldr rB, =sTable` + `lsls`/`adds`), wodurch ganze Struct-Tabellen zerbrechen
- **`libc strcpy` stoppt am ersten `0x00`-Byte (Gen-3-Leerzeichen)** und verursacht Stack-Überläufe, sobald eine Übersetzung das erste Leerzeichen verschiebt
- **Unausgerichtete XSE-Skriptzeiger (`loadpointer`, `msgbox`, `bufferstring`, `trainerbattle`)**, die reine 4-Byte-Scanner übersehen
- **Pixelbreiten-Überläufe** in Dialogboxen (`208 px`) oder Pokédex-Rahmen (`230 px`)
- **Aufwendige Versions-Ports** bei neuen Upstream-ROM-Ständen

Glyphwerk bündelt **PCS-Codec, profilgesteuerten Relokator, Versions-Port-Matcher, Binär-Gates, LZ77-Kachelwerkzeuge und den deterministischen mGBA-QA-Bot-Router** in einem MIT-lizenzierten Python-Toolkit ohne Pflicht-Abhängigkeiten.

## Im Einsatz

Glyphwerk ist aus der deutschen Fan-Übersetzung von Pokémon Unbound entstanden. Es ist die öffentliche, ROM-freie Fassung der Sicherheitsregeln, mit denen dieses Projekt baut: In-place zuerst, Tabellenbasis- und Grafikschutz, die Binär-Gates und der Breiten-Linter. Beide finalen Releases vom 8. Dezember 2026 sind so gebaut und geprüft:

- [v2.1.0](https://github.com/pokemon-unbound-de/pokemon-unbound-de/releases/tag/port-v2.1.0) für Unbound 2.1.1.1 (aktuelle Unbound-Version)
- [v1.1.0](https://github.com/pokemon-unbound-de/pokemon-unbound-de/releases/tag/v1.1.0) für Unbound 1.0.1

Die Übersetzung verteilt nur Patches, nie ROMs.

**Community:** [Glyphwerk International](https://discord.gg/f57UWx5xPc) ist der Discord für weitere ROM-Hack-Übersetzungen in allen Sprachen. Welche Hacks wir übersetzen und wie weit sie sind, steht auf [glyphwerk.github.io/de](https://glyphwerk.github.io/de/).

**Neu hier?** Issues mit dem Label [`good first issue`](https://github.com/glyphwerk/glyphwerk/labels/good%20first%20issue) sind klein, brauchen keine ROM und nennen die Datei, um die es geht. Siehe [CONTRIBUTING.md](CONTRIBUTING.md).

## Schnellstart (ohne echte ROMs)

```bash
pip install -e ".[dev]"

# Synthetische Unit- und Integrationstests ausfuehren (ohne echte ROM)
pytest -v

# Eigenstaendige 64-KB-Synthetik-ROM-Demo inkl. aller Safety-Gates starten
python examples/minimal_synthetic_demo/run_demo.py

# CLI-Werkzeuge nutzen
glyphwerk encode "Pokéball-Größe\nZeile 2"
glyphwerk width "Hallo Welt!\nDas passt sauber." --max-px 208
glyphwerk secret-scan .
```

## Kernmodule
- **`glyphwerk.codec`**: Verlustfreier Gen-3-PCS-Encoder/Decoder (`\p` vs. `\pk\mn`, `FC`-Argumentlängen, `FD`/`F7`/`F8`/`F9`, `[#HHHH]`) + pixelgenauer Breiten-Linter (`font_widths_bpre.json`).
- **`glyphwerk.rom`**: 4B- & unausgerichteter XSE-Zeigerscanner, fail-closed Zeigersperrliste, `0xFF`-Pool-Relokator (`+2 B`-Terminatorschutz, LZ77-`graphic_lock_ranges`, Zeigerketten-Schutz) und Thumb-Tabellenbasis-Wächter (`table_guard`).
- **`glyphwerk.extract`**: Konservative ROM-Textextraktion über ausgerichtete und XSE-Zeiger: strikte PCS-Prüfung, Steuercode-Argumentlängen, Wortgrenzen, Byteanteil-Filter, Deduplizierung und ein lokales Zeigerstellen-Manifest. Die Ausgabe bleibt im privaten Projekt; Glyphwerk liefert keine Spieltexte mit.
- **`glyphwerk.porter`**: Versions-Anker-Matcher (`anchor_match`), optimal balancierter N-Zeilen-Umbruch (`dex_wrap`), EN-geguardeter Tabellen-Patcher (`tables`) und externer `flips`-BPS-Wrapper (`bps`, ohne GPLv3-Binärdatei im Repo).
- **`glyphwerk.language`**: Prüfbare Sprachprofile für EN/DE/FR/IT/ES mit Alphabet, Grundzeichen und Probe-Texten; `glyphwerk language check` findet fehlende oder nicht kodierbare Glyphen und NFC-Abweichungen in einem Katalog. `language plan` entwirft eine russische Ein-Byte-Remap aus freien PCS-Slots, ohne lateinische Glyphen zu recyceln; Planungsprofile bleiben sichtbar unbenutzbar, bis Schrift- und Fensterproben vorliegen.
- **`glyphwerk.gfx`**: Reiner Python-LZ77-Codec (GBA BIOS Typ `0x10`) und 4bpp-Kachel-Audit.
- **`glyphwerk.gates`**: `gfx_pointers`, `strcpy_safety`, `rom_header`, `text_diff`, `terminology`, `secret_scan`.
- **`glyphwerk.bot`**: Deterministischer BFS-Weltrouter mit **Live-RAM-Flag-Auswertung (`LiveFlags`)** und fail-closed Skript-Warps + konfigurierbares BPRE-`explorer.lua` für mGBA.

## FAQ

### Welche Sprachen und Spiele?

**Spiele:** Glyphwerk ist für die Gen-3-Engine des GBA gebaut. Es gibt ein vollständiges Profil, [`profiles/firered_bpre.json`](profiles/firered_bpre.json) (FireRed BPRE Rev 0), und eine Vorlage für erweiterte 32-MB-Projekte im CFRU-Stil, [`profiles/cfru_template.json`](profiles/cfru_template.json), deren Adressen man für das eigene Projekt einträgt, sowie eine [Radical-Red-4.1-Vorlage](profiles/radicalred_v41_template.json), die zeigt, wie ein 32-MB-FireRed-Hack ohne geratene Adresse aufgenommen wird. Andere Gen-3-Spiele brauchen ein eigenes Profil; getestet ist bisher keines. Das mGBA-Bot-Skript (`explorer.lua`) nutzt standardmäßig FireRed-RAM-Adressen; andere lassen sich mit `glyphwerk bot header` aus einem Profil erzeugen (`BOT_WRAM`).

**Was nicht von der Sprache abhängt:** Zeigerscan (4-Byte und unausgerichtete XSE-Zeiger), Freiraum-Vergabe, die Binär-Gates (`gfx_pointers`, `rom_header`, Tabellenbasis-Wächter) und die Portierung zwischen Basis-ROM-Ständen arbeiten mit Bytes und Adressen, nicht mit Wörtern.

**Was von der Sprache abhängt:** Zeichentabelle und Zeichenbreiten.
- Der Codec ([`glyphwerk/codec/pcs.py`](glyphwerk/codec/pcs.py)) hat die westliche Gen-3-Zeichentabelle fest eingebaut (Englisch, Deutsch, Französisch, Italienisch, Spanisch).
- Die Zeichenbreiten kommen aus [`glyphwerk/codec/font_widths_bpre.json`](glyphwerk/codec/font_widths_bpre.json) (westliche FireRed-Schrift). `FontWidths.load(pfad)` nimmt auch eine andere Breitendatei.
- Das Spielprofil ([Schema](docs/GAME_PROFILE_SCHEMA.md)) hält Boxgrößen (`windows`) und maximale Pufferbreiten (`buffer_max_px`) fest. Der Breiten-Linter bekommt die Boxgrenze als Argument (`max_line_px`, CLI `--max-px`).

**Japanisch:** heute nicht unterstützt, eine japanische ROM haben wir nicht getestet. Japanische Gen-3-ROMs haben eine eigene Zeichentabelle und Schrift. Nötig wären eine japanische Zeichentabelle, japanische Zeichenbreiten und eine Möglichkeit, Tabelle und Breiten je Profil zu wählen (heute ist die Tabelle im Codec fest).

**Beiträge willkommen:** Wer ein Profil für ein anderes Spiel, eine andere Region oder Sprache beitragen will, öffnet bitte zuerst ein Issue und nennt die ROM (Spielcode aus dem Header bei `0xAC`) und woher die Offsets stammen. Profile enthalten nur Offsets und Größen: niemals ROMs, Spielstände oder ausgelesene Spieltexte anhängen.

## Dokumentation
- [Architektur (DE)](docs/ARCHITECTURE.de.md) · [Architecture (EN)](docs/ARCHITECTURE.md)
- [Byteguards und native Textprüfung](docs/GUARDED_RELEASE.md)
- [Spiel- und Sprachprofile planen](docs/LANGUAGE_PROFILES.md)
- [ROM-Hacks onboarden: Planungsprofile aus Strukturzahlen (EN)](docs/ROM_HACK_ONBOARDING.md)
- [Spielprofil-Schema](docs/GAME_PROFILE_SCHEMA.md)
- [Text extrahieren: zeigerreferenzierte PCS-Strings (EN)](docs/TEXT_EXTRACTION.md): Katalog und Zeigerstellen-Manifest aus dem ROM, mit strikter Validierung und Deduplizierung; die Ausgabe gehört ins private Projekt.
- [Übersetzungs-Pipeline: PO-Austausch und Spielprüfungen (EN)](docs/LOCALIZATION_PIPELINE.md): Kataloge als gettext-PO oder XLIFF 2.0 für Weblate, Crowdin, Phrase, memoQ, Trados oder Poedit, Rückimport mit Schutz vor geänderten Quelltexten, Prüfung jeder Zeile auf Zeichensatz, Steuercodes, Fensterbreite, Zeilen pro Seite und Bytebudget. `glyphwerk l10n width` prüft jede übersetzte Zeile gegen eine nativ kalibrierte Fensterbreite, auch wenn der Katalog keine Fensterfelder hat, und listet die breitesten Einträge je Kategorie. `glyphwerk l10n fill` füllt exakte, eindeutige Begriffe aus einem PokeAPI-Glossar vor und markiert sie als KI-Entwurf. `glyphwerk l10n build` schreibt den Katalog anschließend in die ROM: in-place im eigenen Quelltext-Fußabdruck, ein gemeinsamer verschobener Strom pro gewachsenem Eintrag, nur sichere Pointer werden umgebogen, jeder Byte wird zurückgelesen. Dazu eine lokale Review-Werkstatt (`glyphwerk l10n review`) mit Live-Prüfung, Stilregeln und Freigabe durch zwei Personen sowie Fortschritt und Erfolge mit `glyphwerk l10n stats`.
- [KI-Entwürfe mit eigenem API-Schlüssel oder lokalem Modell (EN)](docs/AI_PROVIDERS.md): Anthropic oder jede OpenAI-kompatible API, oder Ollama und llama.cpp; Modell je Rolle selbst wählen, Kostenbremse und Kontingent-Stopp; jeder Entwurf wird geprüft und bleibt bis zur menschlichen Bestätigung markiert.
- [Gesammelte Erkenntnisse & Fehlerklassen](docs/ERKENNTNISSE.md)
- [Eingebrannte Pixelfonts messen und neu setzen (EN)](docs/STRIP_FONTS.md)
- [Bot-Harness-Anleitung](docs/BOT_HARNESS.md) · [Web-Patcher: BPS-Releases im Browser (EN)](docs/WEB_PATCHER.md)
- [Multi-Agent-Review-Workflow](docs/MULTI_AGENT_WORKFLOW.md)
- [Rechtlicher Hinweis (Clean-Room)](LEGAL_NOTICE.md)

## Danke

- **Maria**: Tests, Sprachprofile, Textextraktion, Onboarding von ROM-Hacks und das Glossar
- **DMkiller**: Forschung zu RAM-Aufbau und Spielständen in CFRU-basierten Spielen
- **Leitplanke**: Rat zu Grafiken und zur Arbeit mit Dekompilierungs-Symbolen
- **Fabian**: die erste Review-Werkstatt, die Projekt-Website und das Wiki

## Lizenz
MIT — siehe [LICENSE](LICENSE) und [LEGAL_NOTICE.md](LEGAL_NOTICE.md).
