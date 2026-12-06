"""Fehler externer Dienste (Mail, IMAP, ntfy, GitHub …) nie als 502 melden: der Webserver von DSM ersetzt
5xx-Antworten durch eine eigene Seite, die echte Fehlermeldung käme nicht in der Oberfläche an."""
from pathlib import Path


def test_no_502_responses():
    app = Path(__file__).resolve().parent.parent / "app"
    hits = [f"{p.relative_to(app)}:{i}" for p in app.rglob("*.py")
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if "HTTPException(502" in line]
    assert not hits, hits
