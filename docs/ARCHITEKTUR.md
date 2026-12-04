# MacScope — Aufbau und Entwicklung

## Datenfluss

```mermaid
flowchart TB
    OS["macOS: NSWorkspace und laufende GUI-Apps"] --> Agent["Benutzer-Agent auf dem Hauptthread"]
    Agent --> DB["SQLite: Ereignisse und Aufträge"]
    Agent --> API["Lokales Dashboard und API"]
    API --> Queue["Begrenzte Aktionswarteschlange"]
    Queue --> Agent
    DB --> API
    Laptop["Browser auf dem Mac-Laptop"] --> Tunnel["SSH-Tunnel über Heimnetz oder VPN"]
    Tunnel --> API
```

Python übernimmt Speicherung, Zugriffsprüfung und HTTP. PyObjC verwendet Apples
AppKit für Ereignisse und die Bedienung laufender Apps. Es gibt keinen
Cloud-Server und kein frei erreichbares Verwaltungsportal. Das Dashboard
besteht aus statischem HTML, CSS und JavaScript ohne extern geladene Schriften,
Bibliotheken oder Dienste.

## Verantwortung der Komponenten

| Datei | Aufgabe |
| --- | --- |
| `macscope/platform_macos.py` | NSWorkspace-Ereignisse, Menüleiste, Snapshot und normale Beenden-Anfrage |
| `macscope/idle.py` | Leerlauf-Erkennung: Zeit seit der letzten Eingabe (CoreGraphics per ctypes), Zustandsmaschine für `user.idle` / `user.active` |
| `macscope/screenlock.py` | Bildschirmsperre: Sitzungs-Dictionary (CoreGraphics per ctypes), Zustandsmaschine für `screen.locked` / `screen.unlocked` |
| `macscope/remotetools.py` | Eingebaute Liste der Fernwartungs-Werkzeuge (Bundle-ID exakt/Präfix, Namensteile), nur erweiterbar |
| `macscope/installs.py` | Neue Apps in `/Applications` und `~/Applications`: Verzeichnisvergleich, Info.plist, Bestand beim Start |
| `macscope/service.py` | Zustand, Begrenzung der Aufträge, Freigabeliste, Bestätigung und Ablauf |
| `macscope/summary.py` | Nutzung je Tag aus gespeicherten Ereignissen: Vordergrund-Zeit je App, Schnitt bei Leerlauf/Ruhezustand/Sperre/Kontowechsel, Lücken |
| `macscope/store.py` | SQLite, Cursor, Aufbewahrung und persistentes Aktionsprotokoll |
| `macscope/websocket.py`, `macscope/stream.py` | Live-Bild Schicht 2: minimales WebSocket, Strom-Protokoll v0, geprüfte Weiterleitung, Demo-Quelle |
| `macscope/recorder.py` | Verwalteter Modus: root-Aufzeichnungsdienst (besitzt die Datenbank) und `RemoteStore` im Agenten, Unix-Socket mit fester Operationsliste |
| `macscope/server.py` | Nur Loopback; Schlüssel-, Host- und Origin-Prüfung |
| `macscope/web/` | Anmeldung, Zeitleiste, Suchfilter, App-Liste, Beenden-Dialog |
| `macscope/demo.py` | Ausdrückliche Simulation, keine echte OS-Aktion |
| `macscope/viewer.py` | Viewer-Naht Schicht 1: Live-Bild-Backends (Phase A: Apple-Bildschirmfreigabe) |
| `macscope/managed.py`, `macscope/watchdog.py` | Verwalteter Modus und root-Wächter |
| `scripts/autostart.py` | Optionaler LaunchAgent im eigenen Benutzerkonto |

Native AppKit-Aufrufe erfolgen auf dem Hauptthread. HTTP-Anfragen stellen
Aufträge in eine begrenzte Warteschlange mit maximal 32 Einträgen; sie rufen
keine AppKit-Aktion aus einem HTTP-Thread auf. Ein einmal pro Sekunde laufender
Timer aktualisiert den Zustand und verarbeitet Aufträge. Jeder DB-Zugriff
bekommt eine eigene, anschließend geschlossene Verbindung; WAL erlaubt
gleichzeitiges Lesen während eines Schreibvorgangs.

## Ereignisse

Ein Ereignis hat eine monoton wachsende ID, eine UTC-Unix-Zeit, einen Typ,
optionale App-Identität und ein JSON-Detailfeld. Die Zeitdarstellung passiert
im Browser in der lokalen Zeitzone. Filter sind SQL-Parameter; Cursor basieren
auf der ID. Beim Start beobachtete Apps werden ausdrücklich nicht als neu
gestartet ausgegeben. Anwendungsereignisse werden während einer sichtbaren
Pause verworfen; Aktionsaufträge bleiben weiterhin protokolliert.

**Leerlauf:** Der Agent fragt jede Sekunde ab, wie lange die letzte Eingabe
(Maus, Tastatur, Trackpad, systemweit) her ist; die Eingabe selbst wird nie
gelesen. Ab der Schwelle (`--idle-minutes` bzw. `idle_minutes`, Standard 5)
entsteht `user.idle`, rückdatiert auf die letzte Eingabe (`details.since`), bei
der nächsten Eingabe `user.active` mit der Dauer (`details.idle_seconds`).
Ruhezustand, gesperrter Bildschirm und Wechsel in ein anderes Konto beenden
einen laufenden Leerlauf ohne Ereignis und setzen die Erkennung aus, solange
einer dieser Gründe besteht; danach zählt nur die Zeit ab diesem Moment.
Während einer Pause entstehen keine Leerlauf-Ereignisse.

**Bildschirmsperre:** Maßgeblich ist der Schlüssel `CGSSessionScreenIsLocked`
im Sitzungs-Dictionary (`CGSessionCopyCurrentDictionary`), jede Sekunde
abgefragt; er steht dort nur, solange gesperrt ist. Die verteilten Mitteilungen
`com.apple.screenIsLocked` / `com.apple.screenIsUnlocked` lösen nur eine
sofortige Abfrage aus und zählen selbst nur, wenn das Dictionary nichts liefert.
Gemeldet werden nur Wechsel: `screen.locked` (beim Agent-Start bereits gesperrt:
`details.initial`) und `screen.unlocked` mit der Dauer (`details.locked_seconds`).

**Fernwartungs-Werkzeuge und neue Apps:** Startet eine App, deren Bundle-ID
oder Name auf der Liste steht (`app.launched`, oder beim Agent-Start schon
laufend: `app.observed`), entsteht zusätzlich `security.remote_tool`
(`details.reason`: `launched` / `running` / `installed`). Alle fünf Sekunden
vergleicht der Agent die `.app`-Bundles in `/Applications` und
`~/Applications` (bis eine Ebene tief). Neue Apps ergeben `app.installed`
(Name, Bundle-ID, Pfad), Fernwartungs-Werkzeuge stattdessen
`security.remote_tool`. Der erste Durchlauf lernt den Bestand; gemeldet werden
dabei nur Apps, deren „Hinzugefügt am“ nach dem letzten Ereignis des vorigen
Laufs liegt (`details.while_offline`; das können auch Updates sein). Einmal
gesehene Pfade bleiben bis zum Ende des Laufs bekannt, damit ein Update, das
das Bundle austauscht, nichts meldet. Blockiert oder entfernt wird nichts.

**Nutzung:** `GET /api/summary?date=JJJJ-MM-TT&days=1..7` liefert je Tag
(Ortszeit-Mitternacht bis Mitternacht) die Vordergrund-Zeit je App, die
Gesamtzeit sowie erste und letzte Aktivität. Grundlage sind nur gespeicherte
Ereignisse: `app.activated` und beim Agent-Start `app.observed` mit
`details.frontmost`. Nicht gezählt werden Leerlauf (ab `details.since`),
Ruhezustand, gesperrter Bildschirm, ein anderes Konto in der Sitzung und
pausierte Aufzeichnung. Lücken werden ausgewiesen statt geschätzt: `stopped`
(zwischen `agent.stopped` und `agent.started`), `unclean` (`agent.started` ohne
vorheriges `agent.stopped`; ab dem letzten Ereignis des vorigen Laufs) und
`paused`. Die Auswertung beginnt 24 Stunden vor dem ersten Tag, damit der
Zustand um Mitternacht bekannt ist. Im verwalteten Modus rechnet der
Aufzeichnungsdienst (Operation `summary`, nur lesend), damit nicht alle
Ereignisse über den Socket müssen.

Ein Zwischenstand im Dashboard wird jede drei Sekunden abgefragt. Die
Standardansicht hält höchstens die jüngsten 500 Ereignisse im DOM. Beim Laden
älterer Einträge pausiert die Live-Nachführung der Zeitleiste; App-Zustand und
Aktionsstatus werden weiter aktualisiert. Die historische Ansicht hält maximal
2.000 Einträge und kann mit „Aktualisieren“ zur Liveansicht zurückkehren.

## Fernaktion und Ergebnis

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> requested: Native Anfrage angenommen
    queued --> not_running: Instanz nicht mehr vorhanden
    queued --> refused: Anfrage abgelehnt
    queued --> expired: Auftrag zu alt
    queued --> failed: Schnittstellenfehler
    requested --> terminated: Instanz nachweislich beendet
    requested --> unconfirmed: Nach 15 Sekunden weiter offen
    queued --> unconfirmed: Agent beendet oder neu gestartet
    requested --> unconfirmed: Agent beendet oder neu gestartet
```

`terminate()` ist nur eine bestätigte Übermittlung der Anfrage. Ein späterer
Snapshot entscheidet über das tatsächliche Ende. Die App-Instanz wird durch
PID, Bundle-ID und Startzeit identifiziert. Vor der Aktion wird die Identität
noch einmal am lebenden AppKit-Objekt geprüft. Es werden keine vom Netzwerk
übermittelten Shell-Befehle oder AppleScript-Fragmente ausgeführt.

## Abgrenzung und Grenzen

- Ein lokaler Benutzer mit Zugriff auf das eigene Benutzerkonto kann auch auf
  dessen Protokolle und Schlüssel zugreifen. Dieses System ist keine
  manipulationssichere forensische Beweissicherung.
- Während der iMac schläft oder ausgeschaltet ist, wird keine Liveverbindung
  angeboten. Nach einem Neustart läuft der Benutzer-Agent erst nach der
  Anmeldung. FileVault und VPN-Start können zusätzlich die Erreichbarkeit
  beeinflussen; beides muss am Zielgerät geprüft werden.
- Der Prototyp nutzt Pythons einfachen HTTP-Server mit kurzen Socket-Timeouts.
  Er ist ausschließlich für Loopback plus SSH gedacht. Für eine externe
  Bereitstellung müsste der Server neu bewertet und ersetzt werden.
- AppKit-Meldungen sind auf die grafische Benutzersitzung begrenzt. Für echte
  Prozessvollständigkeit wären EndpointSecurity-Ereignisse bzw. ein etablierter
  Collector zu integrieren; Polling genügt dafür nicht.

## Nächste Schritte

1. iMac-Version feststellen und native Abnahme durchführen.
2. Tatsächlich auf dem Mac verwendete Abhängigkeiten fixieren.
3. Bei Bedarf signierte `.app` mit eingebettetem Python erstellen; auf beiden
   Prozessorarchitekturen testen und anschließend notarisierten Installer bauen.
4. Eigene Firefox-Erweiterung für aktive URLs und Tab-Ereignisse entwickeln.
5. Konfigurierbare Datei- und System-Collector ergänzen, jeweils mit sichtbarem
   Erfassungsumfang und eigener Lastmessung.
6. Ereignisse bei Bedarf auf den Laptop replizieren; Wiederaufnahme über
   Ereignis-ID statt vollständiger Datenbankkopien implementieren.

Für den ersten einzelnen iMac sind FastAPI, eine SPA-Buildkette, Postgres oder
ein zentraler Message Broker nicht erforderlich. Bei mehreren Geräten oder
einem umfangreicheren Aktionsmodell lässt sich die HTTP-Schicht getrennt
weiterentwickeln.

## Live-Bild und Fernsteuerung

Konzept der austauschbaren Viewer-Naht (Phase A: Apple-Bildschirmfreigabe,
Phase B: eigenes Swift-Modul): [VIEWER-NAHT.md](VIEWER-NAHT.md).
