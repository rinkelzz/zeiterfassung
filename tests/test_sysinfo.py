"""„Problem melden“: vorausgefülltes GitHub-Issue."""
from urllib.parse import parse_qs, urlsplit

from app import __version__, sysinfo


def test_dsm_version(tmp_path):
    f = tmp_path / "VERSION"
    f.write_text('majorversion="7"\nproductversion="7.2.2"\nbuildnumber="72806"\nsmallfixnumber="3"\n')
    assert sysinfo.dsm_version(f) == "7.2.2-72806 Update 3"
    f.write_text('productversion="7.1.1"\nbuildnumber="42962"\nsmallfixnumber="0"\n')
    assert sysinfo.dsm_version(f) == "7.1.1-42962"
    assert sysinfo.dsm_version(tmp_path / "fehlt") == ""
    f.write_text("unsinn")
    assert sysinfo.dsm_version(f) == ""


def test_issue_url():
    u = urlsplit(sysinfo.issue_url())
    assert (u.scheme, u.netloc) == ("https", "github.com") and u.path.endswith("/issues/new")
    q = parse_qs(u.query)
    assert q["template"] == ["fehler.yml"] and q["version"] == [__version__] and q["python"][0]
