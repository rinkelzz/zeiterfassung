"""Clickjacking-Schutz: Seiten und API-Antworten dürfen nur von der App selbst eingerahmt werden."""
from fastapi.testclient import TestClient

from app.main import app


def test_frame_headers():
    with TestClient(app) as c:
        for path in ("/", "/api/v1/auth/me"):
            r = c.get(path)
            assert "frame-ancestors 'self'" in r.headers.get("content-security-policy", ""), path
            assert r.headers.get("x-frame-options") in ("SAMEORIGIN", "DENY"), path
