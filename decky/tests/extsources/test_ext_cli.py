"""python -m inkterface_core.extsources: try a source with a local answer, no install, no network."""
import json

import pytest
from extlib import EXAMPLES, ics, source_folder

from inkterface_core.extsources.__main__ import main

NOW = "2026-12-01T08:00:00+01:00"
FEED = ics("UID:1\nSUMMARY:Standup\nDTSTART:20261202T093000Z\nDTEND:20261202T100000Z")


def out(capsys):
    c = capsys.readouterr()
    return c.out, c.err


def test_ical_example_with_a_local_feed(tmp_path, capsys):
    body = tmp_path / "feed.ics"
    body.write_text(FEED)
    assert main([str(EXAMPLES / "ical-calendar"), "--body", str(body), "--set", "url=https://x.example/a.ics", "--set", "timezone=Europe/Berlin", "--now", NOW]) == 0
    o, e = out(capsys)
    doc = json.loads(o)
    assert doc["ext.ical-calendar.next_title"] == "Standup" and doc["ext.ical-calendar.next_start"] == "2026-12-02T10:30:00+01:00" and e == ""


def test_http_json_with_a_local_answer(tmp_path, capsys):
    body = tmp_path / "r.json"
    body.write_text('{"main": {"temp": 4}}')
    d = source_folder(tmp_path)
    assert main([str(d), "--body", str(body)]) == 0
    o, e = out(capsys)
    assert json.loads(o) == {"ext.demo-src.temp": 4, "ext.demo-src.name": None} and "no value for: name" in e


def test_not_configured_prints_a_warning_and_nothing(tmp_path, capsys):
    body = tmp_path / "feed.ics"
    body.write_text(FEED)
    assert main([str(EXAMPLES / "ical-calendar"), "--body", str(body)]) == 0
    o, e = out(capsys)
    assert json.loads(o) == {} and "not configured: set url" in e


def test_code_source_needs_allow_code_and_then_runs(capsys):
    assert main([str(EXAMPLES / "hello-code-source")]) == 1
    assert "--allow-code" in out(capsys)[1]
    assert main([str(EXAMPLES / "hello-code-source"), "--allow-code", "--set", "greeting=moin", "--now", NOW]) == 0
    assert json.loads(out(capsys)[0]) == {"ext.hello-code-source.greeting": "moin", "ext.hello-code-source.minute": 0}


@pytest.mark.parametrize("args, needle", [
    (["--body", "{body}"], "malformed JSON"),                       # an http_json answer that is not JSON
    ([], "needs --body"),
    (["--body", "/nonexistent/x"], "No such file"),
    (["--body", "{body}", "--set", "nokey"], "expected key=value"),
    (["--body", "{body}", "--set", "city=5"], "must be string"),
    (["--body", "{body}", "--now", "2026-12-01T08:00:00"], "needs an offset"),
    (["--body", "{body}", "--now", "yesterday"], "Invalid isoformat"),
])
def test_problems_exit_1_with_a_reason(tmp_path, capsys, args, needle):
    body = tmp_path / "r.txt"
    body.write_text("not json")
    d = source_folder(tmp_path)
    code = main([str(d)] + [a.replace("{body}", str(body)) for a in args])
    assert code == 1
    err = out(capsys)[1]
    assert needle in err


def test_invalid_package_lists_every_problem(tmp_path, capsys):
    d = source_folder(tmp_path)
    (d / "source.json").write_text(json.dumps({"schema": 1, "id": "demo-src", "name": "x", "version": "1", "author": "a", "kind": "rss"}))
    assert main([str(d)]) == 1
    err = out(capsys)[1]
    assert "version" in err and "kind" in err
