"""Gemeinsame Testumgebung – wird vor allen Testdateien geladen."""
import os
import tempfile
from datetime import timedelta

import pytest

os.environ["ZE_DATA_DIR"] = tempfile.mkdtemp()
os.environ["ZE_ADMIN_PASSWORD"] = "admin-passwort"
os.environ["ZE_PUBLIC_URL"] = "https://zeit.example.de"
os.environ["ZE_MAIL_SCHEDULER"] = "0"
os.environ["ZE_UPDATE_CHECK"] = "0"


@pytest.fixture
def advance_clock(monkeypatch):
    """Stempelzeit für schnelle API-Tests kontrolliert weiterstellen."""
    from app.routers import clock, stamp

    now = clock.now_utc()
    monkeypatch.setattr(clock, "now_utc", lambda: now)
    monkeypatch.setattr(stamp, "now_utc", lambda: now)

    def advance(seconds=1):
        nonlocal now
        now += timedelta(seconds=seconds)

    return advance
