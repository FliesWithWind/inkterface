"""The iCalendar reader: time zones, all-day events, recurrence, cancelled and broken events."""
import datetime as dt

import pytest
from extlib import BERLIN, NOW, UTC, ics

from inkterface_core.extsources.ical import IcalError, parse_ical

pytestmark = pytest.mark.skipif(BERLIN is None, reason="no tz database on this machine")


def run(text, now=NOW, tz=BERLIN, n=5):
    return parse_ical(text, now, tz, n)


def titles(res):
    return [e["title"] for e in res.events]


def starts(res):
    return [e["start"] for e in res.events]


# ---- times and zones ------------------------------------------------------------------------------------
def test_utc_tzid_and_floating_times():
    res = run(ics(
        "UID:1\nSUMMARY:utc\nDTSTART:20261201T130000Z\nDTEND:20261201T140000Z",
        "UID:2\nSUMMARY:newyork\nDTSTART;TZID=America/New_York:20261201T090000\nDTEND;TZID=America/New_York:20261201T100000",
        "UID:3\nSUMMARY:floating\nDTSTART:20261201T180000\nDTEND:20261201T190000"))
    # all shown in the source zone (Berlin, +01:00)
    assert dict(zip(titles(res), starts(res))) == {"utc": "2026-12-01T14:00:00+01:00", "newyork": "2026-12-01T15:00:00+01:00",
                                                    "floating": "2026-12-01T18:00:00+01:00"}
    assert titles(res) == ["utc", "newyork", "floating"]   # soonest first


def test_floating_time_uses_the_source_zone():
    utc = run(ics("UID:1\nSUMMARY:x\nDTSTART:20261201T180000\nDTEND:20261201T190000"), tz=UTC)
    assert utc.events[0]["start"] == "2026-12-01T18:00:00+00:00"


def test_day_and_time_are_ready_to_print():
    e = run(ics("UID:1\nSUMMARY:x\nDTSTART;TZID=Europe/Berlin:20261204T193000\nDTEND;TZID=Europe/Berlin:20261204T203000")).events[0]
    assert (e["day"], e["time"], e["all_day"]) == ("Fri 04 Dec", "19:30", False)


def test_all_day_events_are_dates_and_end_is_exclusive():
    e = run(ics("UID:1\nSUMMARY:offsite\nDTSTART;VALUE=DATE:20261203\nDTEND;VALUE=DATE:20261205\nLOCATION:Lake")).events[0]
    assert (e["start"], e["end"], e["all_day"], e["time"], e["day"], e["location"]) == (
        "2026-12-03", "2026-12-05", True, "all day", "Thu 03 Dec", "Lake")


def test_all_day_without_end_lasts_one_day_and_today_counts():
    res = run(ics("UID:1\nSUMMARY:today\nDTSTART;VALUE=DATE:20261201", "UID:2\nSUMMARY:yesterday\nDTSTART;VALUE=DATE:20261130"))
    assert titles(res) == ["today"]
    assert res.events[0]["end"] == "2026-12-02"


def test_duration_instead_of_dtend():
    res = run(ics("UID:1\nSUMMARY:x\nDTSTART:20261201T130000Z\nDURATION:PT1H30M",
                  "UID:2\nSUMMARY:week\nDTSTART;VALUE=DATE:20261201\nDURATION:P1W"))
    ends = {e["title"]: e["end"] for e in res.events}
    assert ends == {"x": "2026-12-01T15:30:00+01:00", "week": "2026-12-08"}


def test_unknown_tzid_falls_back_to_the_source_zone_with_a_warning():
    res = run(ics("UID:1\nSUMMARY:x\nDTSTART;TZID=W. Europe Standard Time:20261201T180000\nDTEND;TZID=W. Europe Standard Time:20261201T190000"))
    assert res.events[0]["start"] == "2026-12-01T18:00:00+01:00"
    assert any("unknown time zone" in w for w in res.warnings)


# ---- what is shown ---------------------------------------------------------------------------------------
def test_past_events_are_dropped_and_running_ones_kept():
    res = run(ics("UID:1\nSUMMARY:over\nDTSTART:20261201T050000Z\nDTEND:20261201T060000Z",
                  "UID:2\nSUMMARY:running\nDTSTART:20261201T060000Z\nDTEND:20261201T080000Z",
                  "UID:3\nSUMMARY:point\nDTSTART:20261201T070000Z",
                  "UID:4\nSUMMARY:pointpast\nDTSTART:20261201T065959Z"))
    assert titles(res) == ["running", "point"]


def test_max_events_and_order():
    body = [f"UID:{i}\nSUMMARY:e{i}\nDTSTART:2026120{9 - i}T100000Z\nDTEND:2026120{9 - i}T110000Z" for i in range(1, 8)]
    res = run(ics(*body), n=3)
    assert titles(res) == ["e7", "e6", "e5"]


def test_cancelled_events_are_skipped():
    res = run(ics("UID:1\nSUMMARY:no\nSTATUS:CANCELLED\nDTSTART:20261202T100000Z", "UID:2\nSUMMARY:yes\nDTSTART:20261202T100000Z"))
    assert titles(res) == ["yes"]


def test_folded_lines_escapes_and_quoted_parameters():
    text = ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:1\r\nSUMMARY:Lunch\\, with\\nteam \\\\ plan\r\nDESCRIPTION:ignored\r\n"
            "LOCATION:Caf\r\n \u00e9 Central\r\nDTSTART;X-NOTE=\"a:b;c\";TZID=\"Europe/Berlin\":20261202T120000\r\n"
            "BEGIN:VALARM\r\nSUMMARY:alarm title\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    e = run(text).events[0]
    assert e["title"] == "Lunch, with team \\ plan"
    assert e["location"] == "Caf\u00e9 Central"   # CRLF + one space is removed, the rest is kept
    assert e["start"] == "2026-12-02T12:00:00+01:00"


def test_empty_title_and_control_characters():
    e = run(ics("UID:1\nSUMMARY:\nDTSTART:20261202T100000Z\nLOCATION:a\x07b")).events[0]
    assert e["title"] == "(no title)" and e["location"] == "a b"


# ---- recurrence ------------------------------------------------------------------------------------------
def test_daily_count_and_interval():
    res = run(ics("UID:1\nSUMMARY:d\nDTSTART:20261201T100000Z\nDTEND:20261201T110000Z\nRRULE:FREQ=DAILY;INTERVAL=2;COUNT=3"), n=10)
    assert [s[:10] for s in starts(res)] == ["2026-12-01", "2026-12-03", "2026-12-05"]


def test_weekly_byday_with_until_date_and_utc():
    rule = "RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR;UNTIL=20261209"
    res = run(ics(f"UID:1\nSUMMARY:w\nDTSTART:20261130T090000Z\nDTEND:20261130T100000Z\n{rule}"), n=10)
    assert [s[:10] for s in starts(res)] == ["2026-12-02", "2026-12-04", "2026-12-07", "2026-12-09"]   # Mon 30 Nov is already over
    base = "UID:1\nSUMMARY:w\nDTSTART:20261130T090000Z\nDTEND:20261130T100000Z\nRRULE:FREQ=WEEKLY;BYDAY=MO,WE;UNTIL="
    assert [s[:10] for s in starts(run(ics(base + "20261207T090000Z"), n=10))] == ["2026-12-02", "2026-12-07"]   # UNTIL is inclusive
    assert [s[:10] for s in starts(run(ics(base + "20261207T085959Z"), n=10))] == ["2026-12-02"]


def test_weekly_interval_two():
    res = run(ics("UID:1\nSUMMARY:w\nDTSTART:20261201T100000Z\nDTEND:20261201T110000Z\nRRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=3"), n=10)
    assert [s[:10] for s in starts(res)] == ["2026-12-01", "2026-12-15", "2026-12-29"]


def test_daily_on_weekdays_only():
    res = run(ics("UID:1\nSUMMARY:d\nDTSTART:20261203T100000Z\nDTEND:20261203T110000Z\nRRULE:FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR"), n=4)
    assert [s[:10] for s in starts(res)] == ["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"]   # no Saturday or Sunday


def test_monthly_skips_months_without_that_day_and_yearly_leap_day():
    res = run(ics("UID:1\nSUMMARY:m\nDTSTART;VALUE=DATE:20261031\nRRULE:FREQ=MONTHLY"), n=3)
    assert starts(res) == ["2026-12-31", "2027-01-31", "2027-03-31"]   # February and April have no 31st
    res = run(ics("UID:1\nSUMMARY:y\nDTSTART;VALUE=DATE:20240229\nRRULE:FREQ=YEARLY"), n=2)
    assert res.events == []   # 2027 has no 29 February and 2028 is past the one year horizon


def test_yearly_birthday_inside_the_horizon():
    res = run(ics("UID:1\nSUMMARY:b\nDTSTART;VALUE=DATE:20000115\nRRULE:FREQ=YEARLY"), n=2)
    assert starts(res) == ["2027-01-15"]


def test_exdate_removes_one_occurrence_and_count_still_counts_it():
    res = run(ics("UID:1\nSUMMARY:d\nDTSTART:20261201T100000Z\nDTEND:20261201T110000Z\nRRULE:FREQ=DAILY;COUNT=3\nEXDATE:20261202T100000Z"), n=10)
    assert [s[:10] for s in starts(res)] == ["2026-12-01", "2026-12-03"]


def test_recurrence_id_replaces_one_occurrence():
    master = "UID:s1\nSUMMARY:standup\nDTSTART:20261201T090000Z\nDTEND:20261201T093000Z\nRRULE:FREQ=DAILY;COUNT=3"
    moved = "UID:s1\nSUMMARY:standup (moved)\nRECURRENCE-ID:20261202T090000Z\nDTSTART:20261202T150000Z\nDTEND:20261202T153000Z"
    res = run(ics(master, moved), n=10)
    assert [(e["title"], e["start"][:16]) for e in res.events] == [
        ("standup", "2026-12-01T10:00"), ("standup (moved)", "2026-12-02T16:00"), ("standup", "2026-12-03T10:00")]
    gone = "UID:s1\nSUMMARY:standup\nSTATUS:CANCELLED\nRECURRENCE-ID:20261202T090000Z\nDTSTART:20261202T090000Z"
    assert [e["start"][:10] for e in run(ics(master, gone), n=10).events] == ["2026-12-01", "2026-12-03"]


def test_recurring_event_keeps_its_wall_clock_time_across_daylight_saving():
    # Berlin switches to summer time on 2027-03-28: a Monday 09:00 meeting stays 09:00 local, so 08:00Z becomes 07:00Z
    text = ics("UID:1\nSUMMARY:m\nDTSTART;TZID=Europe/Berlin:20270315T090000\nDTEND;TZID=Europe/Berlin:20270315T100000\nRRULE:FREQ=WEEKLY;COUNT=4")
    res = run(text, now=dt.datetime(2027, 3, 14, tzinfo=UTC), n=4)
    assert starts(res) == ["2027-03-15T09:00:00+01:00", "2027-03-22T09:00:00+01:00", "2027-03-29T09:00:00+02:00", "2027-04-05T09:00:00+02:00"]


def test_a_series_that_started_years_ago_and_a_series_past_the_horizon():
    res = run(ics("UID:1\nSUMMARY:old\nDTSTART:20200105T100000Z\nDTEND:20200105T110000Z\nRRULE:FREQ=WEEKLY"), n=2)
    assert starts(res) == ["2026-12-06T11:00:00+01:00", "2026-12-13T11:00:00+01:00"]
    res = run(ics("UID:1\nSUMMARY:far\nDTSTART:20300105T100000Z\nDTEND:20300105T110000Z\nRRULE:FREQ=WEEKLY"), n=2)
    assert res.events == []


@pytest.mark.parametrize("rule, part", [
    ("FREQ=MONTHLY;BYDAY=2MO", "BYDAY"), ("FREQ=MONTHLY;BYSETPOS=1;BYDAY=MO", "BYSETPOS"), ("FREQ=HOURLY", "FREQ=HOURLY"),
    ("FREQ=YEARLY;BYMONTH=3", "BYMONTH"), ("FREQ=MONTHLY;BYMONTHDAY=5", "BYMONTHDAY"), ("FREQ=WEEKLY;WKST=SU", "WKST"),
    ("FREQ=DAILY;BYHOUR=9", "BYHOUR")])
def test_unsupported_rrule_parts_show_the_first_occurrence_only_with_a_warning(rule, part):
    res = run(ics(f"UID:1\nSUMMARY:x\nDTSTART:20261203T100000Z\nDTEND:20261203T110000Z\nRRULE:{rule}"), n=5)
    assert len(res.events) == 1
    assert any(part in w for w in res.warnings)


def test_rdate_is_reported():
    res = run(ics("UID:1\nSUMMARY:x\nDTSTART:20261203T100000Z\nRDATE:20261210T100000Z\nRRULE:FREQ=DAILY;COUNT=2"))
    assert len(res.events) == 1 and any("RDATE" in w for w in res.warnings)


def test_daily_rule_that_can_never_match_ends():
    # every 7 days from a Thursday, but only Monday and Tuesday: no date ever matches (and the loop must stop)
    res = run(ics("UID:1\nSUMMARY:x\nDTSTART:20261203T100000Z\nRRULE:FREQ=DAILY;INTERVAL=7;BYDAY=MO,TU"))
    assert res.events == []


# ---- broken input ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["", "hello", "{}", "BEGIN:VEVENT\nEND:VEVENT", None, b"BEGIN:VCALENDAR"])
def test_not_an_icalendar_raises_ical_error(text):
    with pytest.raises(IcalError):
        run(text)


def test_empty_calendar_is_fine():
    assert run("BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n").events == []


@pytest.mark.parametrize("bad", [
    "UID:1\nSUMMARY:x", "UID:1\nSUMMARY:x\nDTSTART:2026-12-02", "UID:1\nSUMMARY:x\nDTSTART:20261302T100000Z",
    "UID:1\nSUMMARY:x\nDTSTART:20261202T256100Z", "UID:1\nSUMMARY:x\nDTSTART:20261202T100000Z\nRRULE:COUNT=2",
    "UID:1\nSUMMARY:x\nDTSTART:20261202T100000Z\nRRULE:FREQ=DAILY;COUNT=zero", "UID:1\nSUMMARY:x\nDTSTART:20261202T100000Z\nDURATION:soon",
    "UID:1\nSUMMARY:x\nDTSTART:20261202T100000Z\nEXDATE:nope\nRRULE:FREQ=DAILY"])
def test_a_broken_event_is_skipped_with_a_warning_and_the_others_survive(bad):
    res = run(ics(bad, "UID:2\nSUMMARY:fine\nDTSTART:20261202T100000Z"))
    assert titles(res) == ["fine"]
    assert res.warnings


def test_end_before_start_and_mismatched_end_types_do_not_break_the_event():
    res = run(ics("UID:1\nSUMMARY:a\nDTSTART:20261202T100000Z\nDTEND:20261202T090000Z",
                  "UID:2\nSUMMARY:b\nDTSTART:20261202T120000Z\nDTEND;VALUE=DATE:20261203"))
    assert titles(res) == ["a", "b"]
    assert all(e["start"] == e["end"] for e in res.events)


def test_extreme_dates_do_not_crash():
    text = ics("UID:1\nSUMMARY:a\nDTSTART:00010101T000000Z\nDTEND:99991231T235959Z", "UID:2\nSUMMARY:b\nDTSTART:99991231T230000Z\nRRULE:FREQ=DAILY",
               "UID:3\nSUMMARY:c\nDTSTART;VALUE=DATE:99991231\nRRULE:FREQ=YEARLY", "UID:4\nSUMMARY:d\nDTSTART;TZID=America/New_York:00010101T000000")
    res = run(text, tz=dt.timezone(dt.timedelta(hours=-5)))
    assert isinstance(res.events, list)


def test_huge_feeds_are_cut_and_warned():
    body = ["UID:%d\nSUMMARY:e\nDTSTART:20270101T100000Z" % i for i in range(2100)]
    res = run(ics(*body))
    assert len(res.events) == 5 and any("very large" in w for w in res.warnings)


def test_warnings_are_capped_and_deduplicated():
    res = run(ics(*["UID:%d\nSUMMARY:x\nDTSTART:2026121%dT100000Z\nRRULE:FREQ=HOURLY;X-A=%d" % (i, i % 10, i) for i in range(50)]))
    assert len(res.warnings) <= 5 and len(set(res.warnings)) == len(res.warnings)


def test_now_must_be_aware():
    with pytest.raises(ValueError):
        parse_ical(ics(), dt.datetime(2026, 12, 1), BERLIN)


# ---- the shared work budget (review: iCal CPU amplification) -------------------------------------------------------
def test_a_crafted_feed_cannot_keep_the_cpu_busy():
    """2000 daily series from 1970 with a huge COUNT (so nothing can be skipped): 40 s of CPU before the shared budget."""
    import time
    body = ["UID:%d\nSUMMARY:e%d\nDTSTART:19700101T100000Z\nDTEND:19700101T110000Z\nRRULE:FREQ=DAILY;COUNT=99999" % (i, i) for i in range(2000)]
    body.insert(0, "UID:ok\nSUMMARY:plain\nDTSTART:20261203T100000Z\nDTEND:20261203T110000Z")
    text = ics(*body)
    assert len(text) < 300_000
    t = time.process_time()
    res = run(text, n=5)
    assert time.process_time() - t < 6.0
    assert any("too many repeating events" in w for w in res.warnings)
    assert 0 < len(res.events) <= 5                               # what was computed is published
    assert "plain" in titles(run(text, n=50))                      # and a plain event is never lost to the budget


def test_the_budget_is_shared_by_all_series_and_spares_plain_events(monkeypatch):
    from inkterface_core.extsources import ical
    monkeypatch.setattr(ical, "TOTAL_STEPS", 50)
    body = ["UID:%d\nSUMMARY:r%d\nDTSTART:20261201T100000Z\nRRULE:FREQ=DAILY;COUNT=500" % (i, i) for i in range(20)]
    body.append("UID:p\nSUMMARY:plain\nDTSTART:20270601T100000Z")
    res = run(ics(*body), n=500)
    assert "plain" in titles(res)                                  # a single event costs nothing
    assert sum(t.startswith("r") for t in titles(res)) <= 50       # all the series together stay inside the 50 steps
    assert any("too many repeating events" in w for w in res.warnings)


def test_the_wall_clock_deadline_stops_the_expansion_too(monkeypatch):
    from inkterface_core.extsources import ical
    import types
    t = iter(range(0, 10_000, 3))
    monkeypatch.setattr(ical, "time", types.SimpleNamespace(monotonic=lambda: next(t)))   # every look at the clock is 3 s later than the last
    monkeypatch.setattr(ical, "TOTAL_SECONDS", 2.0)
    res = run(ics("UID:1\nSUMMARY:x\nDTSTART:20261201T100000Z\nRRULE:FREQ=DAILY;COUNT=99999"), n=400)
    assert any("too many repeating events" in w for w in res.warnings)
    assert 0 < len(res.events) <= 256                                # stopped at the first look at the clock (every 256 steps)


def test_a_realistic_calendar_is_not_cut():
    """300 weekly and daily series that began years ago: the walk starts near today, so the budget is nowhere near spent."""
    body = ["UID:%d\nSUMMARY:w%d\nDTSTART:20150105T100000Z\nDTEND:20150105T110000Z\nRRULE:FREQ=WEEKLY;BYDAY=MO,WE" % (i, i) for i in range(200)]
    body += ["UID:d%d\nSUMMARY:d%d\nDTSTART;VALUE=DATE:20180101\nRRULE:FREQ=DAILY;INTERVAL=3" % (i, i) for i in range(100)]
    res = run(ics(*body), n=5)
    assert res.warnings == [] and len(res.events) == 5


@pytest.mark.parametrize("rule", ["FREQ=DAILY", "FREQ=DAILY;INTERVAL=3;BYDAY=MO,FR", "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,SA", "FREQ=MONTHLY;INTERVAL=5",
                                  "FREQ=YEARLY;INTERVAL=2", "FREQ=WEEKLY;UNTIL=20270105"])
def test_jumping_over_the_past_gives_the_same_events_as_walking_all_of_it(rule, monkeypatch):
    from inkterface_core.extsources import ical
    text = ics(f"UID:1\nSUMMARY:s\nDTSTART:20090303T080000Z\nDTEND:20090303T230000Z\n" + f"RRULE:{rule}")
    fast = run(text, n=8)
    monkeypatch.setattr(ical._Budget, "tick", lambda self: True)
    orig = ical._series
    monkeypatch.setattr(ical, "_series", lambda first, rl, budget, skip_to=None: orig(first, rl, budget, None))   # never skip
    slow = run(text, n=8)
    assert fast.events == slow.events and fast.events


# ---- daylight saving: an event keeps its REAL length (review) -----------------------------------------------------------
def test_a_recurring_event_that_spans_the_spring_forward_hour_ends_at_the_right_instant():
    # 01:30 to 03:30 is two real hours on an ordinary Sunday; on 2027-03-28 (02:00 -> 03:00 in Berlin) it must still be two real hours
    text = ics("UID:1\nSUMMARY:night\nDTSTART;TZID=Europe/Berlin:20270321T013000\nDTEND;TZID=Europe/Berlin:20270321T033000\nRRULE:FREQ=WEEKLY;COUNT=3")
    res = run(text, now=dt.datetime(2027, 3, 20, tzinfo=UTC), n=3)
    assert [(e["start"], e["end"]) for e in res.events] == [
        ("2027-03-21T01:30:00+01:00", "2027-03-21T03:30:00+01:00"),
        ("2027-03-28T01:30:00+01:00", "2027-03-28T04:30:00+02:00"),      # two real hours: 00:30Z to 02:30Z
        ("2027-04-04T01:30:00+02:00", "2027-04-04T03:30:00+02:00")]


def test_duration_is_exact_time_across_the_change():
    res = run(ics("UID:1\nSUMMARY:x\nDTSTART;TZID=Europe/Berlin:20270328T013000\nDURATION:PT2H"), now=dt.datetime(2027, 3, 20, tzinfo=UTC))
    assert res.events[0]["end"] == "2027-03-28T04:30:00+02:00"


def test_a_multi_day_series_keeps_its_wall_clock_end_after_the_first_instance_crossed_a_daylight_saving_change():
    # Fri 09:00 to Mon 17:00; the first instance (27 to 30 Mar 2026) crosses spring forward on the 29th
    text = ics("UID:1\nSUMMARY:trip\nDTSTART;TZID=Europe/Berlin:20260327T090000\nDTEND;TZID=Europe/Berlin:20260330T170000\nRRULE:FREQ=WEEKLY;COUNT=3")
    res = run(text, now=dt.datetime(2026, 3, 26, tzinfo=UTC), n=3)
    assert [(e["start"], e["end"]) for e in res.events] == [
        ("2026-03-27T09:00:00+01:00", "2026-03-30T17:00:00+02:00"),
        ("2026-04-03T09:00:00+02:00", "2026-04-06T17:00:00+02:00"),     # was 16:00 when the whole length was taken as elapsed time
        ("2026-04-10T09:00:00+02:00", "2026-04-13T17:00:00+02:00")]


def test_a_duration_of_days_is_nominal_and_the_rest_exact():
    res = run(ics("UID:1\nSUMMARY:x\nDTSTART;TZID=Europe/Berlin:20260327T090000\nDURATION:P3DT8H"), now=dt.datetime(2026, 3, 26, tzinfo=UTC))
    assert res.events[0]["end"] == "2026-03-30T17:00:00+02:00"


def test_an_end_in_another_zone_than_the_start_is_exact_time():
    text = ics("UID:1\nSUMMARY:flight\nDTSTART;TZID=Europe/Berlin:20261202T100000\nDTEND;TZID=America/New_York:20261202T120000\nRRULE:FREQ=DAILY;COUNT=2")
    res = run(text, n=2)
    assert [e["end"] for e in res.events] == ["2026-12-02T18:00:00+01:00", "2026-12-03T18:00:00+01:00"]
