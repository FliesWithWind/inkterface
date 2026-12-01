"""Property-based tests: the JSONPath subset and the iCalendar reader never crash, whatever they are given."""
import datetime as dt

import pytest

pytest.importorskip("hypothesis")  # optional: a bare `pip install pytest` still runs the rest of the suite

from extlib import BERLIN, NOW, UTC  # noqa: E402
from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

from inkterface_core.extsources import jsonpath as J  # noqa: E402
from inkterface_core.extsources.ical import IcalError, parse_ical  # noqa: E402
from inkterface_core.screens import DataSnapshot  # noqa: E402

PBT = settings(max_examples=120, derandomize=True, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])

JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=8),
    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(alphabet="abc-_ 01", max_size=4), c, max_size=4),
    max_leaves=25)
NAMES = st.sampled_from(["a", "b", "0", "a-b", "k_1", "c"])
SEGMENTS = st.one_of(NAMES.map(lambda n: "." + n), NAMES.map(lambda n: f"['{n}']"), st.integers(-5, 5).map(lambda i: f"[{i}]"), st.just("[*]"))
PATHS = st.lists(SEGMENTS, max_size=J.MAX_SEGMENTS).map(lambda s: "$" + "".join(s))


@PBT
@given(PATHS, JSON)
def test_a_valid_path_never_raises_on_any_json(path, doc):
    value = J.evaluate(J.parse(path), doc)
    assert value is None or isinstance(value, (bool, int, float, str, list, dict))


@PBT
@given(JSON)
def test_the_root_path_is_the_document(doc):
    assert J.evaluate(J.parse("$"), doc) == doc


@PBT
@given(st.text(max_size=60))
def test_parse_accepts_or_raises_path_error_for_any_text(text):
    try:
        segs = J.parse(text)
    except J.PathError:
        return
    assert text.startswith("$") and len(segs) <= J.MAX_SEGMENTS
    J.evaluate(segs, {"a": [1, {"b": 2}]})


@PBT
@given(st.lists(NAMES, min_size=1, max_size=4), st.integers())
def test_a_path_finds_what_was_put_there(keys, leaf):
    doc = leaf
    for k in reversed(keys):
        doc = {k: doc}
    assert J.evaluate(J.parse("$" + "".join(f"['{k}']" for k in keys)), doc) == leaf


# ---- iCalendar: arbitrary text ------------------------------------------------------------------------------------------------
def run(text):
    try:
        return parse_ical(text, NOW, BERLIN, 5)
    except IcalError:
        return None


@PBT
@given(st.text(max_size=400))
def test_arbitrary_text_never_crashes_the_parser(text):
    run(text)
    run("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\n" + text + "\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


PROPS = st.sampled_from(["DTSTART", "DTEND", "DURATION", "RRULE", "EXDATE", "RECURRENCE-ID", "SUMMARY", "LOCATION", "UID", "STATUS", "RDATE"])
VALUES = st.one_of(
    st.from_regex(r"[0-9]{8}(T[0-9]{6}Z?)?", fullmatch=True), st.from_regex(r"P[0-9]{0,3}[WDHMS]?T?[0-9]{0,3}[HMS]?", fullmatch=True),
    st.from_regex(r"FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY|HOURLY)(;(INTERVAL|COUNT)=[0-9]{1,4}|;BYDAY=[A-Z0-9,-]{0,12}|;UNTIL=[0-9]{8}(T[0-9]{6}Z)?){0,4}", fullmatch=True),
    st.text(max_size=20))
PARAMS = st.sampled_from(["", ";VALUE=DATE", ";TZID=Europe/Berlin", ";TZID=Nope/Zone", ';X="a:b"'])
LINES = st.tuples(PROPS, PARAMS, VALUES).map(lambda t: f"{t[0]}{t[1]}:{t[2]}")


@PBT
@given(st.lists(st.lists(LINES, max_size=8), max_size=5))
def test_structured_but_hostile_events_never_crash_and_always_respect_the_limits(events):
    body = "".join("BEGIN:VEVENT\r\n" + "\r\n".join(lines) + "\r\nEND:VEVENT\r\n" for lines in events)
    res = parse_ical("BEGIN:VCALENDAR\r\n" + body + "END:VCALENDAR\r\n", NOW, BERLIN, 5)
    assert len(res.events) <= 5 and len(res.warnings) <= 5
    keys = {"title", "start", "end", "all_day", "location", "day", "time"}
    assert all(set(e) == keys for e in res.events)
    # soonest first (an all-day date counts from midnight in the source zone)
    def when(e):
        return dt.datetime.fromisoformat(e["start"]).replace(tzinfo=BERLIN) if e["all_day"] else dt.datetime.fromisoformat(e["start"])

    assert [when(e) for e in res.events] == sorted(when(e) for e in res.events)


@PBT
@given(st.integers(1, 40), st.integers(1, 6), st.integers(0, 6))
def test_a_daily_series_has_exactly_count_events(count, interval, offset):
    start = dt.date(2026, 12, 1) + dt.timedelta(days=offset)
    text = (f"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:1\r\nSUMMARY:s\r\nDTSTART;VALUE=DATE:{start:%Y%m%d}\r\n"
            f"RRULE:FREQ=DAILY;INTERVAL={interval};COUNT={count}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    res = parse_ical(text, dt.datetime(2026, 11, 1, tzinfo=UTC), UTC, 50)
    assert len(res.events) == count
    days = [dt.date.fromisoformat(e["start"]) for e in res.events]
    assert all((b - a).days == interval for a, b in zip(days, days[1:]))


@PBT
@given(JSON)
def test_whatever_a_source_publishes_a_screen_can_read_without_raising(doc):
    snap = DataSnapshot({"ext.demo.x": doc})
    for path in ("ext.demo.x", "ext.demo.x[0]", "ext.demo.x.a", "ext.demo.x[1].a[0]"):
        snap.get(path)
        snap.number(path), snap.string(path), snap.series(path), snap.time(path)
