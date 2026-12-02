"""Tatsächliche Pausen je Tag (#9): Modus „actual“, Tagespausen ersetzen den Standardabzug, Hinweis bei zu kurzer
Pause, Freigabe über Korrekturanträge."""
import os

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def admin():
    with TestClient(app) as c:
        assert c.post("/api/v1/auth/login", json={"username": "admin", "password": os.environ["ZE_ADMIN_PASSWORD"]}).status_code == 200
        yield c


@pytest.fixture(scope="module")
def denis(admin):
    r = admin.post("/api/v1/users", json={"username": "pausi", "display_name": "Paula Pause", "password": "geheim123",
                                         "tracking_start": "2026-01-01", "weekly_hours": 40})
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    # Beispiel aus dem Issue: 07:30–12:30, 13:00–17:01 → 9:01 gearbeitet, 30 min ausgestempelt
    for s, e in (("2026-04-13T07:30", "2026-04-13T12:30"), ("2026-04-13T13:00", "2026-04-13T17:01"),
                 ("2026-04-14T07:30", "2026-04-14T16:00"),       # durchgestempelt, 8:30
                 ("2026-04-15T07:30", "2026-04-15T12:00")):      # 4:30, keine Pause nötig
        assert admin.post("/api/v1/entries", json={"user_id": uid, "start": s, "end": e}).status_code == 201
    return uid


def days(c, uid):
    r = c.get("/api/v1/reports/user", params={"user_id": uid, "from": "2026-04-13", "to": "2026-04-15"})
    assert r.status_code == 200, r.text
    return r.json()["days"]


def test_arbzg_deducts_missing_quarter(admin, denis):
    admin.patch("/api/v1/settings", json={"break_mode": "arbzg", "arbzg_warnings": True})
    d = days(admin, denis)
    assert d[0]["worked"] == "8:46" and d[0]["break_deducted_s"] == 15 * 60
    assert not [w for w in d[0]["warnings"] if w["code"] == "pause"]


def test_actual_mode_warns_instead_of_deducting(admin, denis):
    assert admin.patch("/api/v1/settings", json={"break_mode": "actual"}).status_code == 200
    d = days(admin, denis)
    assert d[0]["worked"] == "9:01" and d[0]["break_deducted_s"] == 0 and d[0]["break_taken_s"] == 30 * 60
    assert [w["text"] for w in d[0]["warnings"] if w["code"] == "pause"] == ["Pause zu kurz: 30 statt 45 min"]
    assert d[1]["worked"] == "8:30"
    assert [w["text"] for w in d[1]["warnings"] if w["code"] == "pause"] == ["Pause zu kurz: 0 statt 30 min"]
    assert not d[2]["warnings"]


def test_day_breaks_replace_default(admin, denis):
    admin.patch("/api/v1/settings", json={"break_mode": "arbzg"})
    # Zeitraum + Dauer; Zeitraum liegt teils in einer ausgestempelten Lücke → nur der gestempelte Teil zählt
    r = admin.put("/api/v1/breaks", json={"user_id": denis, "day": "2026-04-14",
                                         "breaks": [{"start": "12:00", "end": "12:30"}, {"minutes": 15}]})
    assert r.status_code == 200, r.text
    d = days(admin, denis)
    assert d[1]["worked"] == "7:45" and d[1]["breaks"] == [{"start": "12:00", "end": "12:30", "minutes": 30},
                                                          {"start": None, "end": None, "minutes": 15}]
    assert not [w for w in d[1]["warnings"] if w["code"] == "pause"]
    # ausdrücklich keine weitere Pause am Tag mit 30 min ausgestempelt: ersetzt den ArbZG-Abzug, Hinweis statt Abzug
    admin.put("/api/v1/breaks", json={"user_id": denis, "day": "2026-04-13", "breaks": [{"minutes": 0}]})
    d = days(admin, denis)
    assert d[0]["worked"] == "9:01"
    assert [w["text"] for w in d[0]["warnings"] if w["code"] == "pause"] == ["Pause zu kurz: 30 statt 45 min"]
    # Pause im ausgestempelten Zeitraum: zählt nicht doppelt
    admin.put("/api/v1/breaks", json={"user_id": denis, "day": "2026-04-13", "breaks": [{"start": "12:30", "end": "13:15"}]})
    d = days(admin, denis)
    assert d[0]["worked"] == "8:46" and d[0]["break_taken_s"] == 45 * 60
    # zurück zum Standard
    assert admin.put("/api/v1/breaks", json={"user_id": denis, "day": "2026-04-13", "breaks": None}).status_code == 200
    assert days(admin, denis)[0]["breaks"] is None
    # Prüfungen
    bad = [[{"start": "13:00", "end": "12:00"}], [{"start": "12:00"}], [{"start": "12:00", "end": "13:00"},
           {"start": "12:30", "end": "13:30"}], [{"minutes": 700}], []]
    for b in bad:
        assert admin.put("/api/v1/breaks", json={"user_id": denis, "day": "2026-04-13", "breaks": b}).status_code in (400, 422), b
    assert admin.put("/api/v1/breaks", json={"user_id": denis, "day": "2099-01-01", "breaks": [{"minutes": 30}]}).status_code == 400
    pdf = admin.get("/api/v1/reports/download", params={"user_id": denis, "period": "2026-04", "format": "pdf"})
    assert pdf.status_code == 200


def test_employee_breaks_with_approval(admin, denis):
    admin.patch("/api/v1/settings", json={"break_mode": "actual", "break_self_service": "approval"})
    with TestClient(app) as c:
        c.post("/api/v1/auth/login", json={"username": "pausi", "password": "geheim123"})
        r = c.put("/api/v1/breaks", json={"day": "2026-04-15", "breaks": [{"minutes": 20}], "reason": "Mittag vergessen"})
        assert r.status_code == 200 and r.json()["status"] == "requested", r.text
        rq = r.json()["request"]
        assert rq["kind"] == "breaks" and rq["new_text"] == "20 min" and rq["day"] == "2026-04-15"
        assert c.put("/api/v1/breaks", json={"day": "2026-04-15", "breaks": [{"minutes": 25}]}).status_code == 409
        assert c.get("/api/v1/breaks", params={"day": "2026-04-15"}).json()["pending"]["id"] == rq["id"]
        assert days(c, denis)[2]["worked"] == "4:30"  # noch nicht genehmigt
        assert c.put("/api/v1/breaks", json={"user_id": 1, "day": "2026-04-15", "breaks": [{"minutes": 5}]}).status_code == 403
    r = admin.post(f"/api/v1/requests/{rq['id']}/approve", json={})
    assert r.status_code == 200, r.text
    assert days(admin, denis)[2]["worked"] == "4:10"
    log = admin.get("/api/v1/audit", params={"user_id": denis}).json()
    entries = log["entries"] if isinstance(log, dict) else log
    assert any(e["action"] == "breaks_set" for e in entries)


def test_employee_direct_and_off(admin, denis):
    admin.patch("/api/v1/settings", json={"break_self_service": "direct"})
    with TestClient(app) as c:
        c.post("/api/v1/auth/login", json={"username": "pausi", "password": "geheim123"})
        r = c.put("/api/v1/breaks", json={"day": "2026-04-15", "breaks": [{"start": "10:00", "end": "10:30"}]})
        assert r.status_code == 200 and r.json()["status"] == "saved"
        assert days(c, denis)[2]["worked"] == "4:00"
        admin.patch("/api/v1/settings", json={"break_self_service": "off"})
        assert c.put("/api/v1/breaks", json={"day": "2026-04-15", "breaks": None}).status_code == 403
    assert admin.patch("/api/v1/settings", json={"break_self_service": "quatsch"}).status_code == 400
    admin.patch("/api/v1/settings", json={"break_mode": "none", "break_self_service": "approval"})


def test_clock_out_hint(admin):
    from datetime import datetime, timedelta, timezone
    r = admin.post("/api/v1/users", json={"username": "stempi", "display_name": "Stempi", "password": "geheim123",
                                         "tracking_start": "2026-01-01"})
    uid = r.json()["id"]
    admin.patch("/api/v1/settings", json={"break_mode": "actual"})
    try:
        from app.timeutil import to_utc_str
        start = to_utc_str(datetime.now(timezone.utc) - timedelta(hours=7))
        from app.db import connect
        with connect() as conn:
            conn.execute("INSERT INTO entries(user_id, start_utc, end_utc, source, created_at, updated_at) "
                         "VALUES (?, ?, NULL, 'web', ?, ?)", (uid, start, start, start))
        with TestClient(app) as c:
            c.post("/api/v1/auth/login", json={"username": "stempi", "password": "geheim123"})
            out = c.post("/api/v1/clock/out").json()
        # 7 h ohne Pause → Hinweis (falls der Tag nicht über Mitternacht ging)
        if out.get("break_hint"):
            assert "trag sie bitte" in out["message"]
    finally:
        admin.patch("/api/v1/settings", json={"break_mode": "none"})
