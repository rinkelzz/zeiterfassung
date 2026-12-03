"""Direktzugriff im Netzwerk (http://NAS:8765) abschaltbar – config.env ZE_HOST, gilt nach Neustart."""
import os

from fastapi.testclient import TestClient

from app import netcfg
from app.config import settings
from app.main import app


def test_write_and_read(tmp_path):
    p = tmp_path / "config.env"
    p.write_text("# Kopf\nZE_PORT=8765\n", encoding="utf-8")
    assert netcfg.configured_lan(p)                       # ohne Eintrag: wie bisher im Netzwerk
    netcfg.write_host("127.0.0.1", p)
    assert not netcfg.configured_lan(p) and "ZE_PORT=8765" in p.read_text(encoding="utf-8")
    netcfg.write_host("0.0.0.0", p)
    assert netcfg.configured_lan(p) and p.read_text(encoding="utf-8").count("ZE_HOST") == 1
    q = tmp_path / "neu.env"
    q.write_text('ZE_HOST=127.0.0.1   # 0.0.0.0 = auch im Netzwerk\n', encoding="utf-8")
    assert not netcfg.configured_lan(q)


def test_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "host", "0.0.0.0")
    with TestClient(app) as c:
        assert c.post("/api/v1/auth/login", json={"username": "admin", "password": os.environ["ZE_ADMIN_PASSWORD"]}).status_code == 200
        s = c.get("/api/v1/settings").json()
        assert s["lan_access"] is True and s["lan_access_configured"] is True
        r = c.post("/api/v1/settings/lan", json={"lan": False}).json()
        assert r == {"lan_access": True, "lan_access_configured": False}  # läuft noch, gilt nach Neustart
        assert "ZE_HOST=127.0.0.1" in (tmp_path / "config.env").read_text(encoding="utf-8")
