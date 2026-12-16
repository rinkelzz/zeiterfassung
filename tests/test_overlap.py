"""#11: Überschneidende Buchungen – lesbare Meldung, Markierung im Monat, Zusammenführen. #12: Apple Watch."""
import os

import pytest
from fastapi.testclient import TestClient

from app import db as dbmod
from app.main import app


@pytest.fixture(scope="module")
def admin():
    with TestClient(app) as c:
        assert c.post("/api/v1/auth/login", json={"username": "admin", "password": os.environ["ZE_ADMIN_PASSWORD"]}).status_code == 200
        yield c


@pytest.fixture(scope="module")
def uid(admin):
    r = admin.post("/api/v1/users", json={"username": "ueberlapp", "display_name": "Ute Überlapp", "password": "geheim123",
                                         "tracking_start": "2026-01-01", "weekly_hours": 40})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def add(admin, uid, s, e):
    r = admin.post("/api/v1/entries", json={"user_id": uid, "start": s, "end": e})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_conflict_message_names_date_and_time(admin, uid):
    a = add(admin, uid, "2026-05-04T07:00", "2026-05-04T12:00")
    b = add(admin, uid, "2026-05-04T12:30", "2026-05-04T16:00")
    r = admin.patch(f"/api/v1/entries/{a}", json={"end": "2026-05-04T13:00"})
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["message"] == "Überschneidet sich mit einer anderen Buchung: Mo 04.05.2026 12:30–16:00 Uhr"
    assert d["conflict"]["id"] == b and d["conflict"]["day"] == "2026-05-04"
    # neue Buchung über Mitternacht in eine bestehende hinein
    add(admin, uid, "2026-05-05T22:00", "2026-05-06T02:00")
    r = admin.post("/api/v1/entries", json={"user_id": uid, "start": "2026-05-06T01:00", "end": "2026-05-06T05:00"})
    assert r.status_code == 409
    assert r.json()["detail"]["message"].endswith("Di 05.05.2026 22:00–Mi 06.05. 02:00 Uhr")
    assert r.json()["detail"]["conflict"]["day"] == "2026-05-05"


def test_merge_takes_earliest_start_and_latest_end(admin, uid):
    a = add(admin, uid, "2026-05-11T07:00", "2026-05-11T12:00")
    b = add(admin, uid, "2026-05-11T12:30", "2026-05-11T16:00")
    # Gehen auf 13:00 gewünscht → mit der zweiten Buchung zusammenführen
    r = admin.post(f"/api/v1/entries/{a}/merge", json={"with_id": b, "end": "2026-05-11T13:00"})
    assert r.status_code == 200, r.text
    assert r.json()["start"].startswith("2026-05-11T07:00") and r.json()["end"].startswith("2026-05-11T16:00")
    ids = [e["id"] for e in admin.get("/api/v1/entries", params={"user_id": uid, "from": "2026-05-11", "to": "2026-05-11"}).json()]
    assert ids == [a]
    log = admin.get("/api/v1/audit", params={"q": f"entry:{a}"})
    if log.status_code == 200:
        assert "entry_merged" in log.text


def test_merge_refuses_separate_entries(admin, uid):
    a = add(admin, uid, "2026-05-12T07:00", "2026-05-12T12:00")
    b = add(admin, uid, "2026-05-12T12:30", "2026-05-12T16:00")
    r = admin.post(f"/api/v1/entries/{a}/merge", json={"with_id": b})
    assert r.status_code == 400 and "nicht" in r.json()["detail"]


def test_existing_overlap_marked_in_report(admin, uid):
    conn = dbmod.connect()
    try:
        # Altbestand: zwei Buchungen gleichzeitig (z. B. aus einem Import) – per API nicht mehr anlegbar
        for s, e in (("2026-05-18T05:00:00+00:00", "2026-05-18T10:00:00+00:00"),
                     ("2026-05-18T09:00:00+00:00", "2026-05-18T14:00:00+00:00")):
            conn.execute("INSERT INTO entries(user_id, start_utc, end_utc, source, created_at) VALUES (?, ?, ?, 'import', ?)",
                         (uid, s, e, s))
        conn.commit()
    finally:
        conn.close()
    rep = admin.get("/api/v1/reports/user", params={"user_id": uid, "from": "2026-05-18", "to": "2026-05-19"}).json()
    assert rep["days"][0]["overlap"] is True and rep["days"][1]["overlap"] is False
    assert rep["totals"]["overlaps"] == 1
    a, b = rep["days"][0]["entry_ids"]
    r = admin.post(f"/api/v1/entries/{a}/merge", json={"with_id": b})
    assert r.status_code == 200, r.text
    rep = admin.get("/api/v1/reports/user", params={"user_id": uid, "from": "2026-05-18", "to": "2026-05-18"}).json()
    assert rep["totals"]["overlaps"] == 0 and rep["days"][0]["worked_s"] > 0


def test_watch_toggle_ignores_double_tap(admin, uid):
    r = admin.post(f"/api/v1/users/{uid}/tokens", json={"label": "Watch"})
    assert r.status_code in (200, 201), r.text
    with TestClient(app) as c:
        h = {"Authorization": f"Bearer {r.json()['token']}"}
        r1 = c.post("/api/v1/clock/toggle?source=watch", headers=h)
        assert r1.status_code == 200 and r1.json()["status"] == "in" and r1.json()["changed"]
        r2 = c.post("/api/v1/clock/toggle?source=watch", headers=h)
        assert r2.json()["status"] == "in" and not r2.json()["changed"] and "Gerade erst" in r2.json()["message"]
        e = admin.get("/api/v1/entries", params={"user_id": uid}).json()
        assert any(x["source"] == "watch" and x["end"] is None for x in e)


@pytest.mark.parametrize("start,end", [
    ("2026-02-11T07:33:21+00:00", "2026-02-11T07:33:21+00:00"),
    ("2026-02-28T23:00:00+00:00", "2026-02-28T22:59:00+00:00"),
])
def test_invalid_duration_visible_and_repairable(admin, uid, start, end):
    from app.timeutil import local_date_of
    day = local_date_of(start)
    params = {"user_id": uid, "from": day, "to": day}
    conn = dbmod.connect()
    try:
        eid = conn.execute(
            "INSERT INTO entries(user_id,start_utc,end_utc,source,created_at,note,travel_in_min) "
            "VALUES (?,?,?,'nfc',?,'Original',5)", (uid, start, end, start)).lastrowid
    finally:
        conn.close()

    def report():
        return admin.get("/api/v1/reports/user", params=params).json()["days"][0]

    d = report()
    assert d["invalid_entry_ids"] == d["entry_ids"] == [eid]
    assert d["worked_s"] == d["travel_min"] == 0 and not d["overlap"]
    entry, = admin.get("/api/v1/entries", params=params).json()
    assert entry["invalid_duration"] and entry["id"] == eid
    # Ein echter Konflikt muss trotz Altbuchung erkennbar bleiben.
    other = add(admin, uid, day + "T08:33", day + "T09:00")
    data = {"start": day + "T08:33", "end": day + "T17:36", "repair_invalid": True}
    url = f"/api/v1/entries/{eid}"
    conflict = admin.patch(url, json=data)
    assert conflict.status_code == 409 and conflict.json()["detail"]["conflict"]["id"] == other
    assert admin.delete(f"/api/v1/entries/{other}").is_success
    saved = admin.patch(url, json=data).json()
    assert saved["id"] == eid and saved["note"] == "Original" and saved["source"] == "nfc"
    assert not saved["invalid_duration"] and saved["edited"]
    assert admin.patch(url, json=data).status_code == 409
    assert report()["invalid_entry_ids"] == [] and report()["worked_s"] > 0
    assert "entry_updated" in admin.get("/api/v1/audit", params={"q": f"entry:{eid}"}).text
