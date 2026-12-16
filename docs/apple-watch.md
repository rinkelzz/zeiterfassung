# Apple Watch einrichten und testen

Öffne **Mein Zugang** und erzeuge einen eigenen QR-Code für die Uhr. Scanne ihn mit dem iPhone
und tippe auf **Direkt zur Apple Watch**. Der Server muss auch von der Uhr erreichbar sein.
Verwende HTTPS. Teile weder den QR-Code noch den persönlichen Schlüssel oder den eingerichteten Kurzbefehl.

## Ohne Buchung prüfen

1. **Verbindung testen** auf der Einrichtungsseite prüft den Zugang auf dem iPhone.
2. Für einen Test direkt auf der Uhr lege in „Kurzbefehle“ den Kurzbefehl **Stempeln** mit zwei Aktionen an.
   - **Inhalte von URL abrufen** mit der Adresse aus Abschnitt 5. Unter „Header“ den Namen
     `Authorization` und den kopierten Wert einschließlich `Bearer` einsetzen. Die Methode zunächst auf **GET** lassen.
   - **Ergebnis anzeigen** mit der Antwort der ersten Aktion.
3. In den Details **Auf Apple Watch anzeigen** einschalten. Auf der Uhr „Stempeln“ in
   „Kurzbefehle“ öffnen. Die Rückmeldung nennt den Status und bestätigt, dass nichts gebucht wurde.
4. Zum Stempeln **GET** auf **POST** ändern. Im Zifferblatt über „Bearbeiten“ die Komplikation
   „Kurzbefehle“ und „Stempeln“ auswählen. Die erste Ausführung kann eine Nachfrage zum Netzwerkzugriff auslösen.

## Import mit signierter Vorlage

1. Auf dem iPhone den **Einrichtungsschlüssel kopieren** und **„Stempeln“ laden** antippen.
2. In „Dateien“ unter „Downloads“ die Datei öffnen und den Kurzbefehl hinzufügen.
3. Bei **„Hier den Schlüssel eintragen“** im Antwortfeld **Alles auswählen → Einsetzen** wählen.
   Der kopierte Inhalt muss den Platzhalter „Schlüssel“ samt Leerzeichen vollständig ersetzen.
   Falls keine Frage erscheint, in „Kurzbefehle“ bei „Stempeln“ auf **…** tippen und den gesamten
   Inhalt der ersten gelben Aktion **Text** ersetzen.
4. Über die Details „Auf Apple Watch zeigen“ prüfen. Eine vorhandene eigene Vorlage beim Test behalten.

Die Vorlage verwendet sofort POST. Mit einem Testkonto ausprobieren, der erste Aufruf bucht bereits.
Der Schlüssel enthält Serveradresse und persönlichen Stempelzugang in lesbarer Form. Er gehört nur in
die eigene Kurzbefehle-App. Bei Verlust den Zugang in der Zeiterfassung widerrufen.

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
