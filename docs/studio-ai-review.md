# Studio-Review mit lokalem Modell

Öffne unter **Texte** bei einer Zeile **KI-Review**. Wähle Ollama oder LM Studio und den Namen eines dort geladenen Modells. Die Anfrage enthält einen Text und geht an den OpenAI-kompatiblen Chat-Endpunkt auf Loopback. Der Dialog zeigt Vorschlag und Begründung zur Prüfung. Bei Namen und Stil bestätigt der Mensch seine Entscheidung ausdrücklich.

**Vorschlag freigeben** speichert einen atomaren JSON-Beleg unter `~/.glyphwerk/desk/reviews/`, beziehungsweise unter `$GLYPHWERK_HOME`. Der Ausgangstext, die Adresse und die ROM-CRC bleiben nachvollziehbar. Der Beleg enthält die geprüfte Fassung für die spätere Text-Pipeline. Die Spiel-ROM wird dabei nicht beschrieben. Der Referenzcheck prüft den PCS-Zeichensatz, Steuerfolgen sowie 208 px pro Zeile.
