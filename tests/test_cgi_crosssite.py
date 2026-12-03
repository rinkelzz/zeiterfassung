"""app.cgi lehnt ändernde Anfragen von fremden Webseiten ab (Schutz zusätzlich zum SynoToken von DSM)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("dsm_proxy_x", str(ROOT / "synology" / "proxy" / "dsm_proxy.py"))
px = importlib.util.module_from_spec(spec)
spec.loader.exec_module(px)


def test_same_origin_ok():
    assert px.cross_site({"HTTP_SEC_FETCH_SITE": "same-origin", "HTTP_ORIGIN": "https://nas:5001", "HTTP_HOST": "nas:5001"}) is None
    assert px.cross_site({"HTTP_ORIGIN": "https://trac.example.org", "HTTP_HOST": "trac.example.org:443"}) is None
    assert px.cross_site({"HTTP_HOST": "nas:5000"}) is None  # alte Clients ohne Origin


def test_foreign_site_blocked():
    assert px.cross_site({"HTTP_SEC_FETCH_SITE": "cross-site", "HTTP_HOST": "nas:5001"})
    assert px.cross_site({"HTTP_ORIGIN": "https://evil.example", "HTTP_HOST": "nas:5001"})
    assert px.cross_site({"HTTP_SEC_FETCH_SITE": "same-site", "HTTP_ORIGIN": "https://x.example.org",
                          "HTTP_HOST": "nas.example.org"})
    assert px.cross_site({"HTTP_ORIGIN": "null", "HTTP_HOST": "nas:5001"})
