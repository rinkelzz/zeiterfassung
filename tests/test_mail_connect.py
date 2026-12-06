"""Verbindung zum Mailserver: IPv4 zuerst, verständlicher Fehler mit allen Versuchen."""
import socket

import pytest

from app import mailer


def _infos(*addrs):
    out = []
    for a in addrs:
        fam = socket.AF_INET6 if ":" in a[0] else socket.AF_INET
        out.append((fam, socket.SOCK_STREAM, 6, "", a))
    return out


def test_ipv4_first(monkeypatch):
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
    port = srv.getsockname()[1]
    # Namensauflösung liefert IPv6 zuerst (unerreichbar) – verbunden wird trotzdem über IPv4
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: _infos(("2001:db8::1", port, 0, 0), ("127.0.0.1", port)))
    s = mailer._connect("mail.example.de", port, 5)
    assert s.getpeername()[0] == "127.0.0.1"
    s.close(); srv.close()


def test_error_lists_all_addresses(monkeypatch):
    free = socket.socket(); free.bind(("127.0.0.1", 0)); port = free.getsockname()[1]; free.close()
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: _infos(("127.0.0.1", port), ("2001:db8::1", port, 0, 0)))
    with pytest.raises(OSError) as e:
        mailer._connect("mail.example.de", port, 2)
    msg = str(e.value)
    assert "mail.example.de" in msg and "127.0.0.1 →" in msg and "2001:db8::1 →" in msg
    assert msg.index("127.0.0.1") < msg.index("2001:db8::1")
