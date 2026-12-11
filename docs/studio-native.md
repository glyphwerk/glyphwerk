# Glyphwerk Studio als eigenes Fenster

Installiere die optionale GUI-Abhängigkeit aus dem Checkout mit `python -m pip install -e ".[desktop]"`. Auf Windows nutzt Studio WebView2. Der lokale Studio-Server bleibt an Loopback gebunden und beendet sich beim Schließen des nativen Fensters. Bei fehlender GUI-Abhängigkeit oder fehlendem Runtime öffnet Studio dasselbe Edge-/Chrome-App-Fenster wie bisher.

Mit `python -m glyphwerk.desk.app` starten. Ein Browser-App-Fenster lässt sich mit `--browser-window` erzwingen. `--no-window` startet nur den Server. Unter Windows legt `powershell -File scripts/windows-studio-shortcut.ps1 -Python <Python-Pfad>` eine Desktop-Verknüpfung an. Der Pfad kann auf einen Python-Interpreter in einer virtuellen Umgebung zeigen.

Die macOS-Konfiguration ist für den WKWebView-Test vorbereitet. Es gibt hier kein Installer-Paket.
