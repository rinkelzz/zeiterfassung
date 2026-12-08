"""#10: Zusammenfassung am letzten Tag des Monats, Abschluss am letzten Tag, http-Hinweis ausblendbar."""
import os
from datetime import datetime, timezone
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from app import summary
from app.db import connect
from app.main import app
from tests.test_reports_mail import FakeSMTP


@pytest.fixture(scope="module")
def admin():
    import threading
    srv = FakeSMTP()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with TestClient(app) as c:
        assert c.post("/api/v1/auth/login", json={"username": "admin", "password": os.environ["ZE_ADMIN_PASSWORD"]}).status_code == 200
        c.patch("/api/v1/settings", json={
            "smtp_host": "127.0.0.1", "smtp_port": srv.server_address[1], "smtp_security": "none",
            "smtp_user": "zeit@example.de", "smtp_password": "richtig", "smtp_from": "zeit@example.de", "mail_transport": "smtp"})
        c.smtp = srv
        yield c
    srv.shutdown()


def test_list_send_last_day(admin):
    admin.post("/api/v1/users", json={"username": "monatsende", "display_name": "Monats Ende", "password": "geheim123",
                                      "tracking_start": "2026-01-01"})
    for x in admin.get("/api/v1/summary-lists").json():
        admin.delete(f"/api/v1/summary-lists/{x['id']}")
    r = admin.post("/api/v1/summary-lists", json={"name": "Lohnbüro", "recipients": "lohn@steuer.de", "auto": True,
                                                  "send_when": "last", "send_hour": 20})
    assert r.status_code == 201, r.text
    lst = r.json()
    assert lst["send_when"] == "last" and lst["send_hour"] == 20
    assert admin.post("/api/v1/summary-lists", json={"name": "x", "send_when": "morgen"}).status_code == 422
    first = admin.post("/api/v1/summary-lists", json={"name": "Chef", "recipients": "chef@firma.de", "auto": True}).json()
    assert first["send_when"] == "first" and first["send_hour"] == 6
    admin.smtp.inbox.clear()
    with connect() as conn:
        # 30.06.2026 19:00 Ortszeit (17:00 UTC): noch nicht
        assert summary.run_due(conn, datetime(2026, 6, 30, 17, 0, tzinfo=timezone.utc)) == []
        # 20:30 Ortszeit: Juni an das Lohnbüro
        r = summary.run_due(conn, datetime(2026, 6, 30, 18, 30, tzinfo=timezone.utc))
        assert r == [{"period": "2026-06", "list": "Lohnbüro", "ok": True}]
        # 1.7. 8 Uhr: Juni an den Chef, das Lohnbüro nicht noch einmal
        r = summary.run_due(conn, datetime(2026, 7, 1, 6, 0, tzinfo=timezone.utc))
        assert r == [{"period": "2026-06", "list": "Chef", "ok": True}]
        assert summary.run_due(conn, datetime(2026, 7, 2, 6, 0, tzinfo=timezone.utc)) == []
        # verpasst (NAS aus): am 3.7. nachholen – hier schon erledigt, daher nichts; Juli noch lange nicht fällig
        assert summary.run_due(conn, datetime(2026, 7, 15, 6, 0, tzinfo=timezone.utc)) == []
    assert sorted(m["msg"]["To"] for m in admin.smtp.inbox) == ["chef@firma.de", "lohn@steuer.de"]
    for x in (lst, first):
        admin.delete(f"/api/v1/summary-lists/{x['id']}")


def test_close_on_last_day(admin):
    r = admin.post("/api/v1/users", json={"username": "letzter", "display_name": "Letzter Tag", "password": "geheim123",
                                         "tracking_start": "2026-06-01"})
    uid = r.json()["id"]
    from app import closing
    import app.closing as cmod
    with connect() as conn:
        with mock.patch.object(cmod, "today_local", return_value=datetime(2026, 6, 30).date()):
            with mock.patch("app.timeutil.now_utc", return_value=datetime(2026, 6, 30, 19, 0, tzinfo=timezone.utc)):
                admin.patch("/api/v1/settings", json={"close_last_day_hour": ""})
                assert not closing.closable(conn, "2026-06")
                admin.patch("/api/v1/settings", json={"close_last_day_hour": "20"})
                assert closing.closable(conn, "2026-06")          # 21 Uhr Ortszeit ≥ 20
                admin.patch("/api/v1/settings", json={"close_last_day_hour": "22"})
                assert not closing.closable(conn, "2026-06")
                assert closing.closable(conn, "2026-05")
                assert not closing.closable(conn, "2026-07")
    assert admin.patch("/api/v1/settings", json={"close_last_day_hour": "25"}).status_code == 422
    admin.patch("/api/v1/settings", json={"close_last_day_hour": ""})
    assert admin.get("/api/v1/settings").json()["close_last_day_hour"] == ""


def test_lan_warn_dismiss(admin):
    assert admin.get("/api/v1/settings").json()["lan_warn_dismissed"] is False
    assert admin.patch("/api/v1/settings", json={"lan_warn_dismissed": True}).json()["lan_warn_dismissed"] is True
    admin.patch("/api/v1/settings", json={"lan_warn_dismissed": False})
