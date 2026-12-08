"""#10: Direktzugriff nur vom eigenen Reverse Proxy (Nginx auf anderem Gerät) erlauben."""
import os

import pytest
from fastapi.testclient import TestClient

from app import netcfg
from app.main import app


def client(ip):
    return TestClient(app, client=(ip, 50000))


@pytest.fixture()
def admin_proxy():
    with client("192.168.1.20") as c:
        assert c.post("/api/v1/auth/login", json={"username": "admin", "password": os.environ["ZE_ADMIN_PASSWORD"]}).status_code == 200
        yield c
        c.post("/api/v1/settings/lan-allow", json={"allow": ""})
    netcfg.set_allowed("")


def test_parse_and_match():
    nets = netcfg.parse_allow("192.168.1.20, 172.16.0.0/12; fd00::/8")
    assert netcfg.peer_allowed("192.168.1.20", nets) and netcfg.peer_allowed("172.17.0.5", nets)
    assert netcfg.peer_allowed("127.0.0.1", nets) and netcfg.peer_allowed("::1", nets)
    assert netcfg.peer_allowed("::ffff:192.168.1.20", nets)
    assert not netcfg.peer_allowed("192.168.1.21", nets) and not netcfg.peer_allowed("testclient", nets)
    assert netcfg.peer_allowed("10.0.0.1", [])
    with pytest.raises(ValueError):
        netcfg.parse_allow("nginx.local")


def test_allowlist_blocks_others(admin_proxy):
    # sich selbst aussperren geht nicht
    r = admin_proxy.post("/api/v1/settings/lan-allow", json={"allow": "192.168.1.99"})
    assert r.status_code == 400 and "aussperren" in r.json()["detail"]
    assert admin_proxy.post("/api/v1/settings/lan-allow", json={"allow": "quatsch"}).status_code == 400
    r = admin_proxy.post("/api/v1/settings/lan-allow", json={"allow": "192.168.1.20, 10.0.0.0/24"})
    assert r.status_code == 200 and r.json()["lan_allow"] == "192.168.1.20, 10.0.0.0/24"
    assert admin_proxy.get("/api/v1/settings").json()["lan_allow"] == "192.168.1.20, 10.0.0.0/24"
    with client("192.168.1.55") as other:
        r = other.get("/api/v1/health")
        assert r.status_code == 403 and "Reverse Proxy" in r.text
    with client("10.0.0.7") as ok:
        assert ok.get("/api/v1/health").status_code == 200
    with client("127.0.0.1") as local:
        assert local.get("/api/v1/health").status_code == 200
