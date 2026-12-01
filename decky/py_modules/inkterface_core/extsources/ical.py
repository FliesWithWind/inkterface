"""iCalendar (RFC 5545) reader for `ical` data sources: the next events of a calendar feed. Standard library only.

`parse_ical(text, now, tz, max_events)` returns the next `max_events` events that have not ended yet, with recurring
events expanded. It never raises for any text except `IcalError` when the text is not an iCalendar at all; a broken
event is skipped and reported in `warnings`.

Supported: UTC (`...Z`), `TZID=<IANA name>`, floating (read in `tz`) and all-day (`VALUE=DATE`) times; `DTEND`,
`DURATION`; `RRULE` FREQ DAILY / WEEKLY / MONTHLY / YEARLY with INTERVAL, COUNT, UNTIL, BYDAY (plain weekdays, for
DAILY as a filter and for WEEKLY), `EXDATE`, `RECURRENCE-ID` overrides (that one occurrence is replaced or, with
STATUS:CANCELLED, removed), `STATUS:CANCELLED`.
Not supported (an event that uses it shows its FIRST occurrence only, plus a warning): HOURLY..SECONDLY, BYSETPOS,
ordinal BYDAY (`2MO`), BYMONTHDAY / BYMONTH other than the start's own, BYYEARDAY, BYWEEKNO, BYHOUR/MINUTE/SECOND,
a WKST other than MO, RDATE. `VTIMEZONE` blocks are ignored: a TZID that is not an IANA name falls back to `tz`
(with a warning). Recurrences are expanded up to HORIZON_DAYS ahead. `RANGE=THISANDFUTURE` is ignored.
"""
from __future__ import annotations

import datetime as dt
import re
import time
from dataclasses import dataclass, field

from .. import tz as tzmod

HORIZON_DAYS = 366
MAX_EVENTS_SCANNED = 2000     # VEVENTs read from one feed
MAX_LINES = 200_000
MAX_STEPS = 20_000            # occurrences one series may walk through (a daily event is good for 54 years)
MAX_ITER = MAX_STEPS * 7      # candidate dates one series may test (BYDAY and month-length rules skip some)
TOTAL_STEPS = 200_000         # ... and ONE budget for the whole feed: the per-series caps alone multiply (2000 x 20000)
TOTAL_SECONDS = 2.0           # wall clock for one parse_ical call; checked every 256 steps
MAX_WARNINGS = 5
_UTC = dt.timezone.utc
_WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_DATE = re.compile(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})(Z?))?")
_DURATION = re.compile(r"([+-]?)P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")
_UNFOLD = re.compile(r"(?:\r\n|\n|\r)[ \t]")
_LINES = re.compile(r"\r\n|\n|\r")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_ESC = re.compile(r"\\(.)")
_SUPPORTED_RRULE = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "WKST", "BYMONTHDAY", "BYMONTH"}


class _Budget:
    """Work one parse_ical call may do in total. When it is spent, recurring events stop expanding and the feed's warning says so."""

    def __init__(self, steps: int, seconds: float):
        self.left, self.deadline, self.n, self.exhausted = steps, time.monotonic() + seconds, 0, False

    def tick(self) -> bool:
        if self.exhausted:
            return False
        self.left -= 1
        self.n += 1
        if self.left <= 0 or ((self.n & 255) == 0 and time.monotonic() > self.deadline):
            self.exhausted = True
        return not self.exhausted


class IcalError(ValueError):
    """The text is not an iCalendar feed."""


@dataclass
class IcalResult:
    events: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def _unescape(v: str) -> str:
    v = _ESC.sub(lambda m: " " if m.group(1) in "nN" else m.group(1), v)
    return " ".join(_CTRL.sub(" ", v).split())


def _split_line(line: str):
    """'DTSTART;TZID="Europe/Berlin":20261201T090000' -> ('DTSTART', {'TZID': 'Europe/Berlin'}, '20261201T090000'), or None."""
    quoted, colon = False, -1
    for i, c in enumerate(line):
        if c == '"':
            quoted = not quoted
        elif c == ":" and not quoted:
            colon = i
            break
    if colon <= 0:
        return None
    head, value = line[:colon], line[colon + 1:]
    parts, cur, quoted = [], [], False
    for c in head:
        if c == '"':
            quoted = not quoted
        if c == ";" and not quoted:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    parts.append("".join(cur))
    name = parts[0].strip().upper()
    params = {}
    for p in parts[1:]:
        k, sep, v = p.partition("=")
        if sep:
            params[k.strip().upper()] = v.strip().strip('"')
    return (name, params, value) if name else None


class _Warn:
    def __init__(self):
        self.items: list[str] = []

    def __call__(self, msg: str) -> None:
        if msg not in self.items and len(self.items) < MAX_WARNINGS:
            self.items.append(msg)


def _parse_value(value: str, params: dict, default_tz, warn):
    """-> a date (all-day) or an aware datetime. ValueError when it is not a date or date-time."""
    m = _DATE.fullmatch(value.strip())
    if not m:
        raise ValueError("bad date")
    y, mo, d, hh, mi, ss, z = m.groups()
    day = dt.date(int(y), int(mo), int(d))
    if hh is None:
        if params.get("VALUE", "DATE").upper() != "DATE":
            raise ValueError("bad date")
        return day
    naive = dt.datetime(day.year, day.month, day.day, int(hh), int(mi), int(ss))
    if z:
        return naive.replace(tzinfo=_UTC)
    tzid = params.get("TZID")
    zone = default_tz
    if tzid:
        zone = tzmod.get_zone(tzid)
        if zone is None:
            warn(f"unknown time zone '{tzid[:40]}', used the source's time zone instead")
            zone = default_tz
    return naive.replace(tzinfo=zone)


def _parse_duration(value: str):
    m = _DURATION.fullmatch(value.strip())
    if not m or not any(m.groups()[1:]):
        raise ValueError("bad duration")
    sign, w, d, h, mi, s = m.groups()
    td = dt.timedelta(weeks=int(w or 0), days=int(d or 0), hours=int(h or 0), minutes=int(mi or 0), seconds=int(s or 0))
    return -td if sign == "-" else td


def _rrule(value: str):
    """-> (rule dict, unsupported part names). ValueError when it has no valid FREQ."""
    parts = {}
    for item in value.split(";"):
        k, sep, v = item.partition("=")
        if sep:
            parts[k.strip().upper()] = v.strip()
    freq = parts.get("FREQ", "").upper()
    if not freq:
        raise ValueError("RRULE without FREQ")
    bad = sorted(k for k in parts if k not in _SUPPORTED_RRULE)
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        bad.append(f"FREQ={freq[:12]}")
    try:
        interval = int(parts.get("INTERVAL", "1"))
        count = int(parts["COUNT"]) if "COUNT" in parts else None
    except ValueError:
        raise ValueError("bad RRULE number") from None
    if interval < 1 or (count is not None and count < 1):
        raise ValueError("bad RRULE number")
    days = None
    if "BYDAY" in parts:
        toks = [t.strip().upper() for t in parts["BYDAY"].split(",") if t.strip()]
        if toks and all(t in _WEEKDAYS for t in toks) and freq in ("DAILY", "WEEKLY"):
            days = sorted({_WEEKDAYS[t] for t in toks})
        else:
            bad.append("BYDAY")
    if parts.get("WKST", "MO").upper() != "MO":
        bad.append("WKST")
    return {"freq": freq, "interval": interval, "count": count, "until": parts.get("UNTIL"), "days": days,
            "bymonthday": parts.get("BYMONTHDAY"), "bymonth": parts.get("BYMONTH")}, sorted(set(bad))


def _add_months(day: dt.date, months: int, dom: int) -> dt.date | None:
    y, m = divmod(day.year * 12 + day.month - 1 + months, 12)
    try:
        return dt.date(y, m + 1, dom)
    except ValueError:   # 31 February: that month has no such day, the rule skips it
        return None


def _series(first: dt.date, rule: dict, budget: _Budget, skip_to: dt.date | None = None):
    """Dates of a recurrence rule, in order, starting with `first` itself. Long: the caller stops it, or the shared `budget`
    does (every candidate date costs one tick). `skip_to` jumps over the part of the series that ends before that date;
    only valid without COUNT (COUNT has to count from the start). OverflowError past year 9999."""
    freq, step = rule["freq"], rule["interval"]
    skip = skip_to is not None and skip_to > first
    if freq == "DAILY":
        k0 = max(0, (skip_to - first).days // step - 1) if skip else 0
        for k in range(k0, k0 + MAX_ITER):
            if not budget.tick():
                return
            d = first + dt.timedelta(days=k * step)
            if rule["days"] is None or d.weekday() in rule["days"]:
                yield d
    elif freq == "WEEKLY":
        days = rule["days"] or [first.weekday()]
        monday = first - dt.timedelta(days=first.weekday())
        k0 = max(0, (skip_to - monday).days // 7 // step - 1) if skip else 0
        for k in range(k0, k0 + MAX_ITER):
            for wd in days:
                if not budget.tick():
                    return
                d = monday + dt.timedelta(days=wd, weeks=k * step)
                if d >= first:
                    yield d
    else:
        per = step * (12 if freq == "YEARLY" else 1)
        k0 = max(0, ((skip_to.year - first.year) * 12 + skip_to.month - first.month) // per - 1) if skip else 0
        for k in range(k0, k0 + MAX_ITER):
            if not budget.tick():
                return
            d = _add_months(first, k * per, first.day)
            if d is not None:
                yield d


def _until(rule: dict, all_day: bool, zone, warn):
    """The UNTIL bound as a date (all-day) or aware datetime (timed), or None."""
    raw = rule["until"]
    if not raw:
        return None
    try:
        v = _parse_value(raw, {}, zone, warn)
    except ValueError:
        warn("bad UNTIL in a repeating event ignored")
        return None
    if all_day:
        return v if isinstance(v, dt.date) and not isinstance(v, dt.datetime) else v.date()
    if not isinstance(v, dt.datetime):   # a date bound includes that whole day
        return dt.datetime.combine(v + dt.timedelta(days=1), dt.time(), tzinfo=zone) - dt.timedelta(microseconds=1)
    return v


@dataclass
class _Ev:
    uid: str
    start: object          # date | aware datetime
    end: object
    title: str
    location: str
    rule: dict | None
    unsupported: list
    exdates: set
    rec_id: object
    cancelled: bool


def _plus(when: dt.datetime, td: dt.timedelta) -> dt.datetime:
    """`when` plus an exact amount of time: across a daylight-saving change the wall clock moves by the missing or extra hour."""
    return (when.astimezone(_UTC) + td).astimezone(when.tzinfo)


def _shift(when: dt.datetime, td: dt.timedelta) -> dt.datetime:
    """`when` plus a DURATION the way RFC 5545 reads it: whole days are nominal (same wall clock time), the rest is exact time."""
    days = dt.timedelta(days=td.days)
    return _plus((when.replace(tzinfo=None) + days).replace(tzinfo=when.tzinfo), td - days)


def _key(v):
    """Comparable identity of an occurrence start (RECURRENCE-ID, EXDATE): the instant, or the date."""
    return v.astimezone(_UTC) if isinstance(v, dt.datetime) else v


def _build(props, default_tz, warn):
    """One VEVENT's property list -> _Ev, or None when it is unusable."""
    by: dict[str, list] = {}
    for name, params, value in props:
        by.setdefault(name, []).append((params, value))
    if "DTSTART" not in by:
        warn("an event without DTSTART was skipped")
        return None
    try:
        p, v = by["DTSTART"][0]
        start = _parse_value(v, p, default_tz, warn)
        all_day = not isinstance(start, dt.datetime)
        end = None
        if "DTEND" in by:
            p, v = by["DTEND"][0]
            end = _parse_value(v, p, default_tz, warn)
            if isinstance(end, dt.datetime) == all_day:
                end = None   # a date end for a timed start (or the reverse) is a broken event: treat as no end
        elif "DURATION" in by:
            td = _parse_duration(by["DURATION"][0][1])
            end = start + dt.timedelta(days=max(td.days + bool(td.seconds), 1)) if all_day else _shift(start, td)
        if end is None:
            end = start + dt.timedelta(days=1) if all_day else start
        if end < start:
            end = start + dt.timedelta(days=1) if all_day else start
        rec_id = None
        if "RECURRENCE-ID" in by:
            p, v = by["RECURRENCE-ID"][0]
            rec_id = _key(_parse_value(v, p, default_tz, warn))
        exdates = set()
        for p, v in by.get("EXDATE", ()):
            for item in v.split(","):
                if item.strip():
                    exdates.add(_key(_parse_value(item, p, default_tz, warn)))
        rule, bad = None, []
        if "RRULE" in by:
            rule, bad = _rrule(by["RRULE"][0][1])
            if rule["bymonthday"] and not (rule["freq"] == "MONTHLY" and rule["bymonthday"] == str(start.day)):
                bad.append("BYMONTHDAY")
            if rule["bymonth"] and not (rule["freq"] == "YEARLY" and rule["bymonth"] == str(start.month)):
                bad.append("BYMONTH")
        if "RDATE" in by:
            bad.append("RDATE")
    except (ValueError, OverflowError):
        warn("an event with an unreadable date or repeat rule was skipped")
        return None
    status = by.get("STATUS", [({}, "")])[0][1].strip().upper()
    return _Ev(uid=(by.get("UID", [({}, "")])[0][1].strip()), start=start, end=end,
               title=_unescape(by.get("SUMMARY", [({}, "")])[0][1])[:200] or "(no title)",
               location=_unescape(by.get("LOCATION", [({}, "")])[0][1])[:200], rule=rule, unsupported=sorted(set(bad)),
               exdates=exdates, rec_id=rec_id, cancelled=status == "CANCELLED")


def _occurrences(ev: _Ev, now: dt.datetime, horizon: dt.datetime, tz, warn, skip: set, limit: int, budget: _Budget):
    """(start, end) of the occurrences of `ev` that have not ended at `now` and begin before `horizon`; at most `limit`."""
    all_day = not isinstance(ev.start, dt.datetime)
    today = now.astimezone(tz).date()
    if all_day:
        length = ev.end - ev.start
    else:
        # the event's own zone decides: whole wall-clock days are nominal, the part of a day after them is exact time, so a
        # Fri 09:00 - Mon 17:00 series that began over a DST change still ends at 17:00 later on
        same_zone = ev.end.tzinfo is ev.start.tzinfo
        days = dt.timedelta(days=max((ev.end.replace(tzinfo=None) - ev.start.replace(tzinfo=None)).days, 0) if same_zone else 0)
        mid = (ev.start.replace(tzinfo=None) + days).replace(tzinfo=ev.start.tzinfo)
        sub = max(ev.end.astimezone(_UTC) - mid.astimezone(_UTC), dt.timedelta(0))
        length = days + sub

    def live(s, e):
        if all_day:
            return e > today
        return e > now if e > s else s >= now

    def early(s):   # the series cannot produce anything more that begins before the horizon
        return (dt.datetime.combine(s, dt.time(), tzinfo=tz) if all_day else s) >= horizon

    out = []
    if ev.rule is None or ev.unsupported:
        if ev.rule is not None:
            warn("repeat rule part not supported (" + ", ".join(ev.unsupported)[:60] + "): showing the first occurrence only")
        if live(ev.start, ev.end) and _key(ev.start) not in skip:
            out.append((ev.start, ev.end))
        return out
    rule = ev.rule
    zone = None if all_day else ev.start.tzinfo
    until = _until(rule, all_day, zone, warn)
    first = ev.start if all_day else ev.start.replace(tzinfo=None).date()
    wall = None if all_day else ev.start.replace(tzinfo=None).time()
    n = steps = 0
    # without COUNT the part of the series that is over before today (less the event's length) need not be walked
    back = length if all_day else length + dt.timedelta(days=1)
    from_day = None if rule["count"] is not None else ((today if all_day else now.astimezone(zone).date()) - back - dt.timedelta(days=1))
    for day in _series(first, rule, budget, from_day):
        steps += 1
        if steps > MAX_STEPS:
            warn("a repeating event is too long to expand, showing what could be")
            break
        s = day if all_day else dt.datetime.combine(day, wall).replace(tzinfo=zone)
        if (until is not None and s > until) or (rule["count"] is not None and n >= rule["count"]) or early(s):
            break
        n += 1
        e = s + length if all_day else _plus((s.replace(tzinfo=None) + days).replace(tzinfo=zone), sub)
        if _key(s) not in skip and live(s, e):
            out.append((s, e))
            if len(out) >= limit:
                break
    return out


def parse_ical(text: str, now: dt.datetime, tz: dt.tzinfo, max_events: int = 5) -> IcalResult:
    """The next `max_events` events of the feed `text` that have not ended at `now`, soonest first.

    Each event is {"title", "start", "end", "all_day", "location", "day", "time"}; `start` / `end` are ISO 8601 strings in
    `tz` (all-day events: a date, and `end` is the day AFTER the last day, as in iCalendar). `day` ("Tue 01 Dec") and `time`
    ("09:30", or "all day") are ready to print: a widget cannot choose a time format per event, and `%a` / `%b` are English."""
    if not isinstance(text, str) or "BEGIN:VCALENDAR" not in text.upper():
        raise IcalError("not an iCalendar feed")
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    warn = _Warn()
    budget = _Budget(TOTAL_STEPS, TOTAL_SECONDS)
    horizon = now + dt.timedelta(days=HORIZON_DAYS)
    props: list | None = None
    nested = 0
    raw_events: list[_Ev] = []
    for n, line in enumerate(_LINES.split(_UNFOLD.sub("", text))):
        if n >= MAX_LINES or len(raw_events) >= MAX_EVENTS_SCANNED:
            warn("the feed is very large, the rest was ignored")
            break
        parsed = _split_line(line)
        if parsed is None:
            continue
        name, params, value = parsed
        if name == "BEGIN":
            if value.strip().upper() == "VEVENT" and props is None:
                props = []
            elif props is not None:
                nested += 1       # VALARM inside an event: its properties are not the event's
        elif name == "END":
            if props is not None and nested:
                nested -= 1
            elif value.strip().upper() == "VEVENT" and props is not None:
                ev = _build(props, tz, warn)
                if ev is not None:
                    raw_events.append(ev)
                props = None
        elif props is not None and not nested:
            props.append((name, params, value))
    overridden: dict[str, set] = {}
    for ev in raw_events:
        if ev.rec_id is not None and ev.uid:
            overridden.setdefault(ev.uid, set()).add(ev.rec_id)
    found: list[tuple] = []
    for ev in raw_events:
        if ev.cancelled:
            continue
        skip = ev.exdates | (overridden.get(ev.uid, set()) if ev.rec_id is None else set())
        try:
            found += [(s, e, ev) for s, e in _occurrences(ev, now, horizon, tz, warn, skip, max_events, budget)]
        except (ArithmeticError, ValueError, IndexError):   # dates near year 1 / 9999, a zone file that cannot answer
            warn("an event with out-of-range dates was skipped")

    if budget.exhausted:
        warn("the feed has too many repeating events to expand in time: some repeats may be missing")

    def order(item):
        s = item[0]
        return dt.datetime.combine(s, dt.time(), tzinfo=tz) if not isinstance(s, dt.datetime) else s

    found.sort(key=lambda it: (order(it), it[2].title))
    events = []
    for s, e, ev in found:
        if len(events) >= max_events:
            break
        all_day = not isinstance(s, dt.datetime)
        try:
            local = s if all_day else s.astimezone(tz)
            events.append({"title": ev.title,
                           "start": local.isoformat() if all_day else local.isoformat(timespec="seconds"),
                           "end": e.isoformat() if all_day else e.astimezone(tz).isoformat(timespec="seconds"),
                           "all_day": all_day, "location": ev.location,
                           "day": local.strftime("%a %d %b"), "time": "all day" if all_day else local.strftime("%H:%M")})
        except (ArithmeticError, ValueError):
            warn("an event with out-of-range dates was skipped")
    return IcalResult(events, warn.items)
