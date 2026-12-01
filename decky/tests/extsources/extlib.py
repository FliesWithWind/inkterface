"""Helpers for the data source package tests: manifests, folders, zips, a fake fetch, a fixed clock."""
import datetime as dt
import json
import sys
from pathlib import Path

DECKY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DECKY / "tests" / "packages"))   # packages_testlib

from packages_testlib import zip_bytes  # noqa: E402,F401

from inkterface_core import tz as tzmod  # noqa: E402
from inkterface_core.sources.netfetch import FetchError  # noqa: E402

EXAMPLES = DECKY / "examples"
UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 1, 7, 0, tzinfo=UTC)   # Tuesday 1 Dec 2026, 08:00 in Berlin
BERLIN = tzmod.get_zone("Europe/Berlin")

GOOD_POLL = '''
def poll(settings, now):
    return {"greeting": settings["greeting"], "minute": now.minute}
'''


def source_doc(pid="demo-src", kind="http_json", **over):
    doc = {"schema": 1, "id": pid, "name": f"Demo {pid}", "version": "1.0.0", "author": "Tester", "kind": kind}
    if kind == "http_json":
        doc.update(url="https://api.example.com/{settings.city}", fields={"temp": "$.main.temp", "name": "$.name"},
                   settings=[{"key": "city", "type": "string", "label": "City", "default": "Berlin"}])
    elif kind == "ical":
        doc.update(url="{settings.url}", timezone="{settings.tz}", max_events=5,
                   settings=[{"key": "url", "type": "string", "default": "", "secret": True},
                             {"key": "tz", "type": "string", "default": ""}])
    else:
        doc.update(provides=["greeting", "minute"], settings=[{"key": "greeting", "type": "string", "default": "hi"}])
    doc.update(over)
    return doc


def source_files(pid="demo-src", kind="http_json", code=None, extra=None, doc=None, **over):
    """name-inside-folder -> bytes."""
    if kind == "code" and code is None:
        code = GOOD_POLL
    files = {"source.json": json.dumps(doc or source_doc(pid, kind, **over)).encode()}
    if code is not None:
        files["source.py"] = code.encode()
    for k, v in (extra or {}).items():
        files[k] = v if isinstance(v, bytes) else v.encode()
    return files


def source_folder(tmp_path, pid="demo-src", **kw):
    d = tmp_path / "src-folders" / pid
    for name, data in source_files(pid, **kw).items():
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_bytes(data)
    return d


def source_zip(pid="demo-src", **kw):
    return zip_bytes(source_files(pid, **kw), top=pid)


class FakeFetch:
    """fetch(url, timeout) -> bytes. `replies` is a list consumed in order (bytes, or an exception to raise); the last one repeats."""

    def __init__(self, *replies):
        self.replies, self.urls = list(replies), []

    def __call__(self, url, timeout=0):
        self.urls.append(url)
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, BaseException):
            raise r
        return r if isinstance(r, bytes) else r.encode()


def fetch_error(msg="boom", status=None):
    return FetchError(msg, status)


def ics(*events):
    """A VCALENDAR with the given VEVENT bodies (each a list of lines or a string)."""
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN"]
    for e in events:
        lines = e.splitlines() if isinstance(e, str) else e
        out += ["BEGIN:VEVENT", *lines, "END:VEVENT"]
    out.append("END:VCALENDAR")
    return "\r\n".join(out) + "\r\n"
