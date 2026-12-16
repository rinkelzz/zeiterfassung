# Apple Watch einrichten und testen

Öffne **Mein Zugang** und erzeuge einen eigenen QR-Code für die Uhr. Scanne ihn mit dem iPhone
und tippe auf **Direkt zur Apple Watch**. Der Server muss auch von der Uhr erreichbar sein.
Verwende HTTPS. Teile weder den QR-Code noch den persönlichen Schlüssel oder den eingerichteten Kurzbefehl.

## Kurzbefehl auf dem iPhone installieren

1. Tippe auf **Verbindung testen**. Dabei wird keine Zeit gebucht.
2. Tippe auf **Einrichtungsschlüssel kopieren** und dann auf **„Stempeln“ laden**.
3. Öffne die Datei unter **Dateien → Downloads** und füge den Kurzbefehl hinzu.
4. Tippe bei **„Hier den Schlüssel eintragen“** ins Antwortfeld.

   > **Zuerst „Schlüssel“ samt Leerzeichen löschen.** Tippe auf **Alles auswählen** und dann auf die Löschtaste. Das Feld muss komplett leer sein.

5. Tippe ins leere Feld und wähle **Einsetzen**. Nur der kopierte Einrichtungsschlüssel darf im Feld stehen.
   Schließe die Einrichtung ab.

Falls die Importfrage fehlt, tippe in „Kurzbefehle“ bei „Stempeln“ auf **…**. Lösche den gesamten
Inhalt der ersten gelben Aktion **Text** und füge dort den kopierten Einrichtungsschlüssel ein.

**Der erste Start bucht sofort.** Der Schlüssel enthält die Serveradresse und deinen persönlichen Stempelzugang.
Bei Verlust der Uhr oder des iPhones den Zugang sperren lassen.

## Direkt vom Zifferblatt stempeln

1. Tippe auf dem iPhone in „Kurzbefehle“ bei „Stempeln“ auf **… → ⓘ** und aktiviere **Auf Apple Watch zeigen**.
2. Halte auf der Uhr das Zifferblatt gedrückt und tippe auf **Bearbeiten**.
3. Wische nach links bis **Komplikationen** und tippe auf die gewünschte Position.
4. Wähle unter **Kurzbefehle** direkt **Stempeln** aus. Der allgemeine App-Eintrag öffnet nur die Übersicht.
5. Drücke die **Digital Crown** zum Speichern und kehre zum Zifferblatt zurück.

Tippe zum Ein- oder Ausstempeln auf „Stempeln“. Falls „Komplikationen“ fehlt, wähle ein Zifferblatt mit anpassbaren Feldern.

## Alternative für einen Verbindungstest direkt auf der Uhr

Lege dafür einen separaten Kurzbefehl mit zwei Aktionen an. So bleibt die importierte Vorlage unverändert.

1. **Inhalte von URL abrufen** mit der Adresse aus Abschnitt 5 der Einrichtungsseite. Unter „Header“
   den Namen `Authorization` und den kopierten Wert einschließlich `Bearer` einsetzen. Die Methode auf **GET** lassen.
2. **Inhalte anzeigen** (je nach iOS „Ergebnis anzeigen“) mit der Antwort der ersten Aktion.

Aktiviere **Auf Apple Watch zeigen** und öffne diesen Testkurzbefehl auf der Uhr.
Die Rückmeldung nennt den Status und bestätigt, dass nichts gebucht wurde.

## Test auf der Synology

- Im erfolgreichen GitHub-Lauf „Tests“ das Artefakt `zeiterfassung-spk` herunterladen und entpacken.
  Im DSM-Paket-Zentrum auf der **Test-NAS** manuell installieren. Gleiche Paket-ID wie die normale App,
  daher vor einem Update sichern. Keine parallele Installation auf derselben DSM-Instanz.
- Testkonto ohne offene Buchung verwenden. Status abrufen und die Monatsansicht kontrollieren.
  Einmal stempeln, sofort erneut tippen (kein Wechsel), mindestens 60 Sekunden warten und ausstempeln.
  Im Monat sollte ein abgeschlossener Eintrag mit Quelle „Apple Watch“ stehen.
- Bei gesperrtem Zugang darf keine weitere Buchung möglich sein.

## Paketbau

Der Versionscommit zählt als Testbuild 0001. Weitere Commits entlang der ersten Elternlinie des
PR-Branches erhöhen die Nummer. Ein erneuter Lauf desselben Commits behält die Nummer bei.
Ab 100 bricht der Testbau ab. Der Release-Workflow setzt 0100. Nur die Veröffentlichung im
Release-Workflow verteilt das Paket an die Paketquelle.

Die mitgelieferte Datei ist der unveränderte iPhone-Export. Für eine neue Variante auf einem Mac **mit aktiver iCloud-Anmeldung** im Repository `python3 synology/watch_shortcut.py --sign` ausführen.
Apple erhält die leere Vorlage zur Signatur. Die erzeugte Datei `app/static/Stempeln.shortcut`
vor dem Paketbau hinzufügen und auf einem iPhone testen. Ohne signierte Datei bietet die
Seite automatisch die manuelle Einrichtung an. Niemals einen personalisierten Kurzbefehl einchecken.

Der macOS-Runner von GitHub Actions hat keine iCloud-Anmeldung. Der Signierversuch mit
`shortcuts sign --mode anyone` ist dort [am 16.12.2026 fehlgeschlagen](https://github.com/rinkelzz/zeiterfassung/actions/runs/49730939884).
Keine Apple-Zugangsdaten im Repository oder im Workflow hinterlegen.
