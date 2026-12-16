"""Apple Watch: Test ohne Buchung, Doppeltipp, Widerruf und SPK-Nummerierung."""
import hashlib
import os
import plistlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from synology import test_build, watch_shortcut


def test_watch_status_toggle_and_revocation(advance_clock):
    url = "/api/v1/clock/watch"
    with TestClient(app) as admin, TestClient(app) as watch:
        assert admin.post("/api/v1/auth/login", json={
            "username": "admin", "password": os.environ["ZE_ADMIN_PASSWORD"]}).status_code == 200
        uid = admin.post("/api/v1/users", json={
            "username": "watch043", "display_name": "Test Uhr", "password": "example123"}).json()["id"]
        tokens = f"/api/v1/users/{uid}/tokens"
        key = admin.post(tokens, json={"label": "Uhr"}).json()["token"]
        h = {"Authorization": "Bearer " + key}
        assert watch.post(url).status_code == 401
        r = watch.get(url, headers=h)
        assert r.status_code == 200 and "Keine Buchung" in r.text and "Ausgestempelt" in r.text
        assert r.headers["cache-control"] == "no-store"
        assert not admin.get("/api/v1/entries", params={"user_id": uid}).json()
        r = watch.post(url, headers=h, json={})
        assert r.headers["content-type"].startswith("text/plain") and "Eingestempelt um" in r.text
        assert "Eingestempelt seit" in watch.get(url, headers=h).text
        assert "Gerade erst" in watch.post(url, headers=h).text
        advance_clock(65)
        assert "Ausgestempelt um" in watch.post(url, headers=h).text
        with db.connect() as conn:
            entry, = conn.execute("SELECT * FROM entries WHERE user_id = ?", (uid,)).fetchall()
            assert entry["source"] == "watch" and entry["end_utc"] > entry["start_utc"]
        tid = admin.get(tokens).json()[0]["id"]
        admin.delete(f"{tokens}/{tid}")
        assert watch.get(url, headers=h).status_code == watch.post(url, headers=h).status_code == 401


def test_watch_setup_and_template():
    with TestClient(app) as client:
        page = client.get("/setup")
        assert "watchTest" in page.text and "watchManual" in page.text
        assert "{{" not in page.text and "Zeiterfassung 0." in page.text
        signed = Path("app/static/Stempeln.shortcut")
        assert 'class="hidden" id="watchAuto"' not in page.text
        assert "Hier den Schlüssel eintragen" in page.text and "Alles auswählen" in page.text
        # Der geprüfte iPhone-Export hat eine Importfrage für das erste Textfeld.
        # Bei einem Austausch auch die Verknüpfungen und die leere Zugangskonfiguration prüfen.
        assert hashlib.sha256(signed.read_bytes()).hexdigest() == (
            "6180f5eb776834e2d114886737c87c5c242cf4da1bac4c65832c142e3fbc7655"
        )
        download = client.get("/static/Stempeln.shortcut")
        assert download.status_code == 200 and download.content.startswith(b"AEA1")
        assert download.content == signed.read_bytes()
    # Der Generator ist unabhängig vom bereits signierten iPhone-Export.
    template = plistlib.loads(plistlib.dumps(watch_shortcut.build()))
    assert "Watch" in template["WFWorkflowTypes"]
    question, = template["WFWorkflowImportQuestions"]
    actions = [a["WFWorkflowActionParameters"] for a in template["WFWorkflowActions"]]
    assert actions[question["ActionIndex"]][question["ParameterKey"]] == ""
    request = actions[-2]
    assert request["WFHTTPMethod"] == "POST"
    assert "Authorization" in str(request["WFHTTPHeaders"])
    assert "https://" not in str(template) and "Bearer " not in str(template)


@pytest.mark.parametrize("distance,expected", [(0, "0001"), (1, "0002"), (98, "0099"), (99, None)])
def test_build_numbers(monkeypatch, distance, expected):
    def fake_git(command, *args):
        return "version_commit" if command == "log" else str(distance)

    monkeypatch.setattr(test_build, "git", fake_git)
    if expected:
        assert test_build.build_number("HEAD") == expected
    else:
        with pytest.raises(ValueError):
            test_build.build_number("HEAD")
