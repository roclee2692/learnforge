# LearnForge v0.2

[简体中文](README.md) · [English](README_EN.md) · **Deutsch**

**Eine Local-first-Lernengine.** Aufgabensammlung, Antworten, Fehleranalysen und Lernnotizen liegen in einem Ordner, den du selbst verwaltest. So kannst du den Chat-Client wechseln, ohne deine Lernhistorie umzuziehen. Objektive Bewertung, rechnerische Prüfung, Protokollierung und Wiederholungsplanung übernimmt das Programm. KI kann beim Erklären, beim Lernen und bei der Bewertung freier Antworten anhand von Kriterien helfen. Die ersten beiden Fachpakete behandeln Betriebssysteme (OS) und Datenbankgrundlagen (DB).

## In fünf Minuten ausprobieren, ohne KI-Konto

Installiere Git und uv und führe dann die folgenden Befehle aus. Das Projekt setzt Python ab Version 3.11 voraus; im Beispiel wird 3.13 verwendet. Die optionale Erweiterung `book` liest PDFs mit Textebene. Behalte den lokalen Quellordner, da die Installation direkt auf ihn verweist.

```bash
git clone https://github.com/roclee2692/learnforge.git
cd learnforge
uv tool install --python 3.13 -e '.[book]'
```

Falls die Shell `lf` nicht findet, führe `uv tool update-shell` aus und öffne das Terminal neu. Führe `lf init-data` nur bei der Ersteinrichtung aus: Der Befehl installiert zwei chinesischsprachige Fachpakete mit Einstufungstests und schreibt die LearnForge-Benutzerkonfiguration neu (der Standard-Datenpfad wird gesetzt, globale Modelleinstellungen werden entfernt). **Überspringe die Initialisierung, wenn du bereits Daten hast.** Starte im vorhandenen Datenordner oder prüfe ihn mit `LF_DATA=/pfad/zu/vorhandenen-daten lf where` und setze dieselbe Variable beim Start der Weboberfläche.

```bash
lf init-data "$HOME/learnforge-data"
lf serve --open
```

Öffnet sich der Browser nicht automatisch, rufe die [Demo mit einer einzelnen Aufgabe](http://127.0.0.1:8765/?view=quiz&ids=os-seed-0001) auf. Gib eine Antwort ab und öffne anschließend die Wiederholungsübersicht («复习面板»). So siehst du, wie die Antwort bewertet und gespeichert wird. Der Server ist nur lokal erreichbar. Ist der Standardport belegt, starte mit `lf serve --open --port 8766` und ändere den Port im Link auf 8766. Mit Strg+C beendest du den Server. Die Oberfläche und die mitgelieferten Aufgaben sind überwiegend auf Chinesisch; dreisprachig ist diese Dokumentation.

## Eine Engine, ein Datenordner, mehrere Zugänge

| Zugang | So startest du |
| --- | --- |
| Lokale Weboberfläche | `lf serve --open`, ohne Chat-Client. |
| Kommandozeile | `lf --help` zeigt die Befehle; `lf where` zeigt den aktiven Datenordner. |
| MCP-fähiger Chat-Client | Richte in einem Client mit Unterstützung für lokales stdio-MCP den Befehl `lf` (bei Bedarf mit absolutem Pfad) und das Argument `mcp` ein. Der [Quellcode der Desktop-Erweiterung](packaging/mcpb/) startet die bereits installierte Engine, installiert sie aber nicht. Ob interaktive Aufgabenkarten angezeigt werden, hängt vom Client ab. |

Bei optionalen KI-Funktionen mit konfigurierter kompatibler API kann die Weboberfläche Aufgaben, Antworten oder Bewertungsmaterial an den Anbieter senden. Ohne API-Schlüssel kannst du den Prompt vor dem Kopieren prüfen. Auch der Chat-Client kann Ausgaben der Werkzeuge verarbeiten. **Local-first bezieht sich auf die Datenspeicherung und die Lernfunktionen ohne KI. Bei Nutzung der KI bleiben nicht unbedingt alle Inhalte auf dem Gerät.**

## Lernablauf und Grenzen der Bewertung

- **Erst lösen, dann nachsehen.** Aufgabenkarten verbergen die Lösung zunächst. Wo vorhanden, helfen gestufte Hinweise. Jeder Einstufungstest umfasst 20 Aufgaben mit insgesamt 100 Punkten; freie Antworten können zunächst unbewertet bleiben.
- **Erst prüfen, dann erklären.** Rechenwerkzeuge prüfen unterstützte Aufgaben. Die SQL-Bewertung führt Abfragen mit den konfigurierten SQLite-Testdaten aus; das beweist keine Gleichwertigkeit für beliebige Daten oder andere Datenbanksysteme.
- **Antworten für die Wiederholungsplanung nutzen, nicht für eine Prüfungsprognose.** Lösungsversuche und Korrekturen werden als Ereignisse erfasst. Übungen zum selben Thema am selben Tag werden zusammengefasst. Empfehlungen erscheinen auf Abruf; `--minutes` ist ein Richtwert, keine harte Grenze. Der angezeigte Lernstand ist eine Schätzung, nicht das Ergebnis des Einstufungstests.
- **Übung und Prüfung trennen.** Halte alte Prüfungen, die du verwenden darfst, für eine unabhängige Bearbeitung zurück, statt sie in die Übungssammlung aufzunehmen. Die Trennung beruht auf Zugriffswegen der Engine und Regeln des Clients; sie ist keine Sandbox des Betriebssystems. In v0.2 folgt die Prüfung auf den Import, sie blockiert das Schreiben nicht. Automatische Aufgabenerstellung, Duplikaterkennung und eine stärkere Trennung sind noch geplant.

## Beispiele für die Kommandozeile

Führe die Beispiele bei Bedarf einzeln aus, nicht als Installationsskript. Das Beispiel zum Prüfungstermin ändert die Einstellungen des aktiven Fachpakets. Importiere vor einem unabhängigen Test eine separat vorbereitete JSONL-Datei mit `lf holdout add os ./held-out-paper.jsonl`. Bearbeite die Aufgaben selbst im Terminal, ohne sie an einen Chat-Client weiterzugeben.

```bash
lf today --minutes 60
lf stats --pack os
lf paper db
lf calc os.page_replace '{"frames":3,"refs":[1,2,3,1,4],"algo":"LRU"}'
lf sql db "SELECT Sname FROM Student WHERE NOT EXISTS (SELECT 1 FROM SC WHERE SC.Sno=Student.Sno AND Cno='1')" --dataset school_edge
lf pack os set exam_date 2027-01-10
lf book add os ./textbook.pdf --name os-textbook --offset 12
lf book find os "银行家算法" --json
lf holdout run os
```

Das Buchbeispiel setzt eine PDF-Datei mit Textebene voraus, die du verwenden darfst. Gedruckte Seite = Seite im PDF-Viewer minus Versatz. Der Beispielwert `12` gilt, wenn die gedruckte Seite 1 im Viewer auf Seite 13 liegt. Scans benötigen zuerst eine Texterkennung (OCR). Prüfe die zitierte Seite mit `book find`. Die mitgelieferten Themengewichte sind Schätzungen und sollten an Lehrbuch und Prüfungsstoff angepasst werden.

## Entwicklung und Projektnotizen

Führe die folgenden Befehle im Quellordner aus. `lf verify` prüft Aufgaben mit verfügbaren Prüfroutinen im aktiven Datenordner, nicht sämtliche Aufgaben.

```bash
uv run --python 3.13 python -m unittest discover tests
lf verify --json
```

- [Projektkontext und Entwurfsziele](CONTEXT.md) · [Entwurfsentscheidungen und frühere Client-Tests](docs/decisions.md)
- [Engine](src/learnforge/) · [Tests](tests/) · [Üben](skills/lf-quiz/SKILL.md) · [Erklären](skills/lf-teach/SKILL.md) · [Wiederholen](skills/lf-review/SKILL.md) · [Lernplanung](skills/lf-plan/SKILL.md)
- Quellen der Fachpakete: [Betriebssysteme](src/learnforge/packs/os/sources.md) · [Datenbankgrundlagen](src/learnforge/packs/db/sources.md)
