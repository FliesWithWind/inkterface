"""Package sources on the registry: declarative tiers, namespacing, secrets, failure handling."""
import json
import logging
import time

import pytest
from extlib import BERLIN, NOW, FakeFetch, fetch_error, ics, source_doc, source_folder

from inkterface_core.extsources import build_source, load_source, validate_source
from inkterface_core.extsources.sources import MAX_OUTPUT_BYTES, CodeSource, HttpJsonSource, IcalSource
from inkterface_core.packages import PackageError
from inkterface_core.sources import Registry, Source, SourceError

SECRET = "tok_9f8e7d6c5b4a"


def make(tmp_path, kind="http_json", values=None, fetch=None, pid="demo-src", **over):
    pkg = load_source(source_folder(tmp_path, pid, kind=kind, **over))
    resolved = pkg.resolve_settings(values)
    return build_source(pkg, resolved, fetch=fetch or FakeFetch("{}"), now=lambda: NOW)


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def wait_for(cond, t=3.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


# ---- http_json ------------------------------------------------------------------------------------------------------
def test_http_json_maps_fields_and_publishes_under_the_ext_prefix(tmp_path):
    f = FakeFetch(json.dumps({"main": {"temp": 3.5}, "name": "Berlin", "extra": 1}))
    s = make(tmp_path, fetch=f, values={"city": "New York/NY"})
    assert (s.name, s.paths, s.interval) == ("ext.demo-src", ("ext.demo-src.temp", "ext.demo-src.name"), 900.0)
    assert s.poll() == {"ext.demo-src.temp": 3.5, "ext.demo-src.name": "Berlin"}
    assert f.urls == ["https://api.example.com/New%20York%2FNY"]   # values are percent-encoded
    assert s.warning is None


def test_http_json_partial_answer_warns_and_nothing_found_fails(tmp_path):
    s = make(tmp_path, fetch=FakeFetch('{"name": "x"}'))
    assert s.poll() == {"ext.demo-src.temp": None, "ext.demo-src.name": "x"} and "temp" in s.warning
    s = make(tmp_path, fetch=FakeFetch('{"other": 1}'), pid="other")
    with pytest.raises(SourceError, match="none of the expected fields"):
        s.poll()


@pytest.mark.parametrize("body", ["not json", "", "[1,", '{"main": {"temp": NaN}}', "[" * 5000, b"\xff\xfe"])
def test_http_json_malformed_answers_are_errors_not_crashes(tmp_path, body):
    with pytest.raises(SourceError, match="malformed JSON"):
        make(tmp_path, fetch=FakeFetch(body)).poll()


def test_transport_failure_keeps_the_status(tmp_path):
    with pytest.raises(SourceError) as e:
        make(tmp_path, fetch=FakeFetch(fetch_error("HTTP 429", 429))).poll()
    assert e.value.status == 429 and "429" in str(e.value)


def test_whole_address_from_a_setting_must_be_https_and_clean(tmp_path):
    over = {"url": "{settings.addr}", "settings": [{"key": "addr", "type": "string", "default": ""}]}
    f = FakeFetch('{"main": {"temp": 1}}')
    s = make(tmp_path, values={"addr": "https://h.example/a?b=c&d=%20"}, fetch=f, **over)
    s.poll()
    assert f.urls == ["https://h.example/a?b=c&d=%20"]           # a setting that opens the template is the address, as is
    for bad in ("http://h.example/", "ftp://h", "file:///etc/passwd", "https://h.example/a b", "https://h\n.example/", "x" * 10):
        s = make(tmp_path, values={"addr": bad}, fetch=FakeFetch("{}"), pid="p" + str(abs(hash(bad)) % 999), **over)
        with pytest.raises(SourceError, match="https://"):
            s.poll()
    s = make(tmp_path, values={"addr": "https://h.example/" + "a" * 2000}, fetch=FakeFetch("{}"), pid="longone", **over)
    with pytest.raises(SourceError, match="https://"):
        s.poll()


def test_an_empty_setting_makes_no_request_and_says_what_is_missing(tmp_path):
    f = FakeFetch("{}")
    s = make(tmp_path, values={"city": ""}, fetch=f)
    assert s.poll() == {} and f.urls == [] and s.warning == "not configured: set city"


def test_warning_is_cleared_by_the_next_good_poll(tmp_path):
    s = make(tmp_path, fetch=FakeFetch('{"name": "x"}', '{"name": "x", "main": {"temp": 1}}'))
    s.poll()
    assert s.warning
    s.poll()
    assert s.warning is None


# ---- namespacing -------------------------------------------------------------------------------------------------------
def test_a_package_cannot_write_outside_its_namespace_in_the_snapshot(tmp_path):
    class Builtin(Source):
        name, interval, paths = "system", 5.0, ("system.cpu.load",)

        def poll(self):
            return {"system.cpu.load": 12.0}

    f = FakeFetch(json.dumps({"main": {"temp": 99}}))
    # fields can only be named like output keys: a dotted or prefixed name is refused when the manifest is loaded
    for key in ("system.cpu.load", "ext.demo-src.x", "../x", "Upper"):
        doc = source_doc(fields={key: "$.main.temp"})
        assert any("output key" in e for e in validate_source(doc))
    reg = Registry([Builtin(), make(tmp_path, fetch=f)])
    reg.poll_due(force=True)
    snap = reg.snapshot()
    assert snap["system.cpu.load"] == 12.0 and snap["ext.demo-src.temp"] == 99
    assert set(snap) - {"_meta"} == {"system.cpu.load", "ext.demo-src.temp", "ext.demo-src.name"}


class _Poll(HttpJsonSource):
    """Lets a test choose what the source 'produced' and runs it through the real output checks."""
    out = None

    def _collect(self):
        return self.out


@pytest.mark.parametrize("out, why", [
    ({"system.cpu.load": 1}, "lowercase letters"), ({"Temp": 1}, "lowercase letters"), ({"1x": 1}, "lowercase letters"),
    ({"other": 1}, "not listed in provides"), ({5: 1}, "lowercase letters"), ([1], "expected an object"), ("x", "expected an object"),
    ({"temp": float("nan")}, "plain JSON"), ({"temp": {1, 2}}, "plain JSON"), ({"temp": "x" * (MAX_OUTPUT_BYTES + 1)}, "max"),
    ({"temp": object()}, "plain JSON")])
def test_output_is_checked_before_it_reaches_the_snapshot(tmp_path, out, why):
    pkg = load_source(source_folder(tmp_path))
    s = _Poll(pkg, pkg.resolve_settings(None), fetch=FakeFetch("{}"))
    s.out = out
    with pytest.raises(SourceError, match=why):
        s.poll()


def test_missing_keys_are_none_so_every_path_is_always_present(tmp_path):
    pkg = load_source(source_folder(tmp_path))
    s = _Poll(pkg, pkg.resolve_settings(None), fetch=FakeFetch("{}"))
    s.out = {"temp": 1}
    assert s.poll() == {"ext.demo-src.temp": 1, "ext.demo-src.name": None}


# ---- secrets ---------------------------------------------------------------------------------------------------------------
def secret_source(tmp_path, fetch):
    over = {"url": "https://h.example/a/{settings.url}", "settings": [{"key": "url", "type": "string", "default": "", "secret": True}]}
    return make(tmp_path, values={"url": SECRET}, fetch=fetch, **over)


@pytest.mark.parametrize("err", [fetch_error(f"cannot reach https://h.example/a/{SECRET}"), fetch_error(f"bad token {SECRET}"),
                                  RuntimeError(f"boom {SECRET}"), ValueError(SECRET)])
def test_secret_values_are_removed_from_errors(tmp_path, err):
    s = secret_source(tmp_path, FakeFetch(err))
    with pytest.raises(SourceError) as e:
        s.poll()
    assert SECRET not in str(e.value)


def test_percent_encoded_secrets_are_removed_too(tmp_path):
    over = {"url": "https://h.example/{settings.k}", "settings": [{"key": "k", "type": "string", "default": "", "secret": True}]}
    s = make(tmp_path, values={"k": "a b/c"}, fetch=FakeFetch(fetch_error("failed for https://h.example/a%20b%2Fc")), **over)
    with pytest.raises(SourceError) as e:
        s.poll()
    assert "a%20b%2Fc" not in str(e.value) and "a b/c" not in str(e.value) and "***" in str(e.value)


def test_secrets_never_reach_the_snapshot_meta_or_logs(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    s = secret_source(tmp_path, FakeFetch(fetch_error(f"nope {SECRET}")))
    reg = Registry([s], clock=Clock())
    reg.poll_due(force=True)
    dump = json.dumps(reg.snapshot(), default=str) + caplog.text + repr(s.last_error)
    assert SECRET not in dump and s.last_error


# ---- ical ------------------------------------------------------------------------------------------------------------------------
def ical(tmp_path, text, values=None, **kw):
    return make(tmp_path, kind="ical", values=values, fetch=FakeFetch(text), **kw)


EVENTS = ics("UID:1\nSUMMARY:Standup\nDTSTART;TZID=Europe/Berlin:20261202T093000\nDTEND;TZID=Europe/Berlin:20261202T100000\nLOCATION:Room 1",
             "UID:2\nSUMMARY:Holiday\nDTSTART;VALUE=DATE:20261224")


def test_ical_publishes_events_and_conveniences(tmp_path):
    s = ical(tmp_path, EVENTS, {"url": "https://cal.example/x.ics", "tz": "Europe/Berlin"})
    out = s.poll()
    assert set(out) == {f"ext.demo-src.{k}" for k in ("events", "count", "next_title", "next_start")}
    assert out["ext.demo-src.count"] == 2 and out["ext.demo-src.next_title"] == "Standup"
    assert out["ext.demo-src.next_start"] == "2026-12-02T09:30:00+01:00"
    assert out["ext.demo-src.events"][1]["all_day"] is True


def test_ical_without_events_is_a_good_poll(tmp_path):
    out = ical(tmp_path, "BEGIN:VCALENDAR\nEND:VCALENDAR", {"url": "https://cal.example/x.ics"}).poll()
    assert out["ext.demo-src.events"] == [] and out["ext.demo-src.next_title"] is None and out["ext.demo-src.count"] == 0


def test_ical_time_zone_setting_changes_the_floating_time(tmp_path):
    text = ics("UID:1\nSUMMARY:x\nDTSTART:20261202T120000\nDTEND:20261202T130000")
    for tz_, want in (("Europe/Berlin", "+01:00"), ("Asia/Tokyo", "+09:00")):
        out = ical(tmp_path, text, {"url": "https://c.example/", "tz": tz_}, pid="p" + tz_[:2].lower()).poll()
        assert out[f"ext.p{tz_[:2].lower()}.next_start"].endswith(want)


def test_ical_unknown_zone_warns_and_empty_zone_uses_the_system_zone(tmp_path):
    s = ical(tmp_path, EVENTS, {"url": "https://c.example/", "tz": "Mars/Base"})
    assert s.poll()["ext.demo-src.count"] == 2 and "unknown time zone" in s.warning
    s = ical(tmp_path, EVENTS, {"url": "https://c.example/", "tz": ""}, pid="sys")
    assert s.poll()["ext.sys.count"] == 2 and s.warning is None


def test_ical_not_configured_and_not_a_calendar(tmp_path):
    f = FakeFetch(EVENTS)
    s = make(tmp_path, kind="ical", fetch=f)
    assert s.poll() == {} and f.urls == [] and "url" in s.warning
    with pytest.raises(SourceError, match="not an iCalendar"):
        ical(tmp_path, "<html>login</html>", {"url": "https://c.example/"}, pid="html").poll()


def test_ical_strips_a_byte_order_mark_and_reports_parser_warnings(tmp_path):
    text = "\ufeff" + ics("UID:1\nSUMMARY:x\nDTSTART:20261202T100000Z\nRRULE:FREQ=HOURLY")
    s = ical(tmp_path, text.encode("utf-8"), {"url": "https://c.example/"})
    assert s.poll()["ext.demo-src.count"] == 1 and "FREQ=HOURLY" in s.warning


def test_ical_events_stay_under_the_output_cap(tmp_path):
    body = [f"UID:{i}\nSUMMARY:{'t' * 190}\nLOCATION:{'l' * 190}\nDTSTART:2027010{1 + i % 9}T100000Z" for i in range(30)]
    s = ical(tmp_path, ics(*body), {"url": "https://c.example/"}, max_events=20)
    out = s.poll()
    assert len(json.dumps(out)) < MAX_OUTPUT_BYTES


# ---- the registry --------------------------------------------------------------------------------------------------------------------
def test_stale_expiry_and_backoff_work_like_built_in_sources(tmp_path):
    c = Clock()
    f = FakeFetch('{"main": {"temp": 1}}', fetch_error("down"))
    s = make(tmp_path, fetch=f)
    reg = Registry([s], clock=c)
    reg.poll_due()
    snap = reg.snapshot()
    assert snap["ext.demo-src.temp"] == 1 and snap["_meta"]["sources"]["ext.demo-src"]["stale"] is False
    c.t += 900
    reg.poll_due()                                   # fails: backs off to 2 x interval, values stay
    assert s.last_error and reg._slots[0].next_due == c.t + 1800
    c.t += 900 * 3 - 900 + 1                         # 3 intervals after the last good poll
    snap = reg.snapshot()
    assert snap["ext.demo-src.temp"] == 1 and snap["_meta"]["sources"]["ext.demo-src"]["stale"] is True
    assert "ext.demo-src.temp" in snap["_meta"]["stale"] and snap["_meta"]["sources"]["ext.demo-src"]["error"] == "down"
    c.t += 900 * 7
    assert reg.snapshot()["ext.demo-src.temp"] is None                         # 10 intervals: gone


def test_a_failing_package_source_does_not_affect_another(tmp_path):
    good = make(tmp_path, fetch=FakeFetch('{"name": "ok"}'), pid="good")
    bad = make(tmp_path, fetch=FakeFetch(fetch_error("x")), pid="bad")
    reg = Registry([bad, good], clock=Clock())
    reg.poll_due()
    snap = reg.snapshot()
    assert snap["ext.good.name"] == "ok" and snap["ext.bad.name"] is None
    assert snap["_meta"]["sources"]["ext.bad"]["error"] and not snap["_meta"]["sources"]["ext.good"]["error"]


def test_watch_and_subscribe_see_ext_keys(tmp_path):
    f = FakeFetch('{"name": "a"}', '{"name": "b"}')
    reg = Registry([make(tmp_path, fetch=f)], clock=Clock())
    seen = []
    reg.subscribe(lambda: seen.append(1))
    reg.watch(["ext.demo-src.events[0].title"])        # not this source's key: no event
    reg.poll_due(force=True)
    assert seen == []
    reg.watch(["ext.demo-src.name"])
    reg.poll_due(force=True)
    assert seen == [1]          # 'a' -> 'b' changed a watched key
    reg.poll_due(force=True)
    assert seen == [1]          # the same value again is not a change


def test_sources_can_be_added_and_removed_while_the_registry_runs(tmp_path):
    reg = Registry([])
    reg.start()
    try:
        s = make(tmp_path, fetch=FakeFetch('{"name": "a"}'))
        reg.add(s)
        assert wait_for(lambda: reg.snapshot().get("ext.demo-src.name") == "a")
        assert reg.remove("ext.demo-src") is True
        snap = reg.snapshot()
        assert "ext.demo-src.name" not in snap and "ext.demo-src" not in snap["_meta"]["sources"]
        assert reg.remove("ext.demo-src") is False
        with pytest.raises(ValueError):
            reg.add(make(tmp_path, fetch=FakeFetch("{}"), pid="dup"))
            reg.add(make(tmp_path, fetch=FakeFetch("{}"), pid="dup"))
    finally:
        reg.stop()
    assert reg._threads == [] and not reg._started


def test_a_removed_source_stops_polling(tmp_path):
    f = FakeFetch('{"name": "a"}')
    reg = Registry([make(tmp_path, fetch=f)])
    reg.start()
    try:
        assert wait_for(lambda: len(f.urls) >= 1)
        reg.remove("ext.demo-src")
        n = len(f.urls)
        time.sleep(0.1)
        assert len(f.urls) == n
        assert wait_for(lambda: all(not t.is_alive() or t.name != "src-ext.demo-src" for t in reg._threads))
    finally:
        reg.stop()


# ---- code tier (the runner and approval are in test_ext_code.py) --------------------------------------------------------------
def test_code_source_reports_a_missing_approval_as_a_failed_poll(tmp_path):
    pkg = load_source(source_folder(tmp_path, kind="code"))

    def refuse():
        raise PackageError("demo-src: needs approval")

    s = CodeSource(pkg, pkg.resolve_settings(None), code_for_run=refuse)
    with pytest.raises(SourceError, match="needs approval"):
        s.poll()


def test_berlin_fixture_exists():
    assert BERLIN is not None


# ---- review: warnings and common encodings of a secret ----------------------------------------------------------------------------
def test_a_secret_in_a_warning_is_removed_too(tmp_path):
    """A secret-flagged time zone setting ended up in 'unknown time zone ...' in the API response."""
    over = {"timezone": "{settings.tz}", "settings": [{"key": "url", "type": "string", "default": "", "secret": True},
                                                      {"key": "tz", "type": "string", "default": "", "secret": True}]}
    s = make(tmp_path, kind="ical", values={"url": "https://c.example/x.ics", "tz": "Secret/Zone-9f8e7d"}, fetch=FakeFetch(EVENTS), **over)
    s.poll()
    assert "unknown time zone" in s.warning and "Secret/Zone-9f8e7d" not in s.warning and "***" in s.warning


def test_secret_forms_cover_the_usual_encodings_and_the_token_part_of_an_address():
    import base64
    import urllib.parse
    from inkterface_core.extsources.sources import secret_forms
    secret = "https://cal.example/private/basic-9f8e7d6c5b4a/events.ics?x=a b&t=\"q\""
    forms = set(secret_forms(secret))
    for echo in (secret, urllib.parse.quote(secret, safe=""), urllib.parse.quote_plus(secret), urllib.parse.quote(secret, safe="/:"),
                 json.dumps(secret)[1:-1], base64.b64encode(secret.encode()).decode(), base64.urlsafe_b64encode(secret.encode()).decode().rstrip("="),
                 "basic-9f8e7d6c5b4a", "/private/basic-9f8e7d6c5b4a/events.ics"):
        assert echo in forms, echo
    assert secret_forms("") == []


@pytest.mark.parametrize("echo", ["basic-9f8e7d6c5b4a", "https%3A%2F%2Fcal.example%2Fprivate%2Fbasic-9f8e7d6c5b4a%2Fevents.ics",
                                  "aHR0cHM6Ly9jYWwuZXhhbXBsZS9wcml2YXRlL2Jhc2ljLTlmOGU3ZDZjNWI0YS9ldmVudHMuaWNz"])
def test_an_error_that_echoes_the_token_or_an_encoding_of_the_address_is_scrubbed(tmp_path, echo):
    full = "https://cal.example/private/basic-9f8e7d6c5b4a/events.ics"
    over = {"url": "{settings.url}", "settings": [{"key": "url", "type": "string", "default": "", "secret": True}]}
    s = make(tmp_path, values={"url": full}, fetch=FakeFetch(fetch_error(f"server said no to {echo}")), **over)
    with pytest.raises(SourceError) as e:
        s.poll()
    assert echo not in str(e.value) and "9f8e7d6c5b4a" not in str(e.value)


def test_removed_sources_do_not_leave_thread_objects_behind(tmp_path):
    reg = Registry([])
    reg.start()
    try:
        for i in range(8):
            reg.add(make(tmp_path, fetch=FakeFetch('{"name": "a"}'), pid=f"s{i}"))
            assert wait_for(lambda: reg.snapshot().get(f"ext.s{i}.name") == "a")
            reg.remove(f"ext.s{i}")
        assert wait_for(lambda: all(not t.is_alive() for t in reg._threads))
        reg.add(make(tmp_path, fetch=FakeFetch('{"name": "a"}'), pid="last"))
        assert len(reg._threads) <= 2          # the live one, plus at most a thread still ending
    finally:
        reg.stop()


def test_the_time_zone_cache_is_bounded():
    from inkterface_core import tz
    for i in range(tz.MAX_CACHED + 50):
        assert tz.get_zone(f"Nope/Zone{i}") is None
    assert len(tz._cache) <= tz.MAX_CACHED
    assert tz.get_zone("Europe/Berlin") is not None


def test_the_scrubber_keeps_ordinary_words_of_a_secret_address():
    """Review: a Google-style address made every error read '*** service unavailable for host ***.google.com'."""
    secret = "https://calendar.google.com/calendar/ical/me%40example.com/private-0123456789abcdef0123456789abcdef/basic.ics"
    over = {"url": "{settings.url}", "settings": [{"key": "url", "type": "string", "default": "", "secret": True}]}
    msg = "calendar service unavailable for host calendar.google.com (ical)"
    import tempfile, pathlib
    s = make(pathlib.Path(tempfile.mkdtemp()), values={"url": secret}, fetch=FakeFetch(fetch_error(msg + " token private-0123456789abcdef0123456789abcdef")), **over)
    with pytest.raises(SourceError) as e:
        s.poll()
    assert msg in str(e.value)                                      # ordinary words stay
    assert "private-0123456789abcdef0123456789abcdef" not in str(e.value)   # the token goes


def test_only_pieces_of_a_secret_address_that_are_long_enough_are_removed_on_their_own():
    from inkterface_core.extsources.sources import MIN_PIECE, secret_forms
    forms = secret_forms("https://h.example/calendar/ical/abcdefghijklmnop/basic.ics")
    assert "calendar" not in forms and "ical" not in forms and "basic.ics" not in forms
    assert "abcdefghijklmnop" in forms and MIN_PIECE == 16


# ---- issue #10: bare tokens of a secret address ---------------------------------------------------------------------------------
def scrubbed(tmp_path, secret, echo):
    over = {"url": "{settings.url}", "settings": [{"key": "url", "type": "string", "default": "", "secret": True}]}
    s = make(tmp_path, values={"url": secret}, fetch=FakeFetch(fetch_error(echo)), **over)
    with pytest.raises(SourceError) as e:
        s.poll()
    return str(e.value)


@pytest.mark.parametrize("echo", ["rejected key Tk9f8e7d", "rejected key Tk9f8e7d%2Bx", "bad value 'abcdefgh'", "api said: Tk9f8e7d."])
def test_a_query_value_of_a_secret_address_echoed_alone_is_removed(tmp_path, echo):
    out = scrubbed(tmp_path, "https://api.example/v1/events?key=Tk9f8e7d&format=json&q=abcdefgh", echo)
    assert "Tk9f8e7d" not in out and "abcdefgh" not in out


def test_ordinary_query_words_and_path_words_stay(tmp_path):
    out = scrubbed(tmp_path, "https://api.example/v1/events?key=Tk9f8e7d&format=json", "events failed for format json on v1")
    assert out == "events failed for format json on v1"


@pytest.mark.parametrize("echo, gone", [("no such token abc123xyz", "abc123xyz"), ("no such token AbCdEfGhi", "AbCdEfGhi")])
def test_a_short_bare_path_token_is_removed_alone(tmp_path, echo, gone):
    secret = f"https://h.example/cal/{gone}"
    out = scrubbed(tmp_path, secret, echo)
    assert gone not in out and "no such token" in out
    assert "cal" in scrubbed(tmp_path, secret, "cal feed down")
