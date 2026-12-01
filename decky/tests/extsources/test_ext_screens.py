"""Screens that use data sources: requires_sources, ext.* bindings and the emulator's --source-data."""
import json

import pytest
from extlib import EXAMPLES
from PIL import Image

from inkterface_core.screens import DataSnapshot, ScreenError, load_screen, validate_screen
from inkterface_core.screens import data as D
from inkterface_core.screens.emulate import emulate, main

CAL = "ical-calendar"


def doc(widgets=None, requires=(CAL,), **over):
    d = {"schema": 1, "id": "cal-demo", "name": "Cal", "version": "1.0.0", "author": "me", "requires_sources": list(requires) if isinstance(requires, tuple) else requires,
         "active": {"widgets": widgets if widgets is not None else [
             {"type": "text", "x": 0, "y": 0, "w": 300, "h": 30, "text": "{ext.ical-calendar.events[0].title}"}]}}
    d.update(over)
    return d


def has(errors, *needles):
    return any(all(n in e for n in needles) for e in errors)


# ---- the validator ---------------------------------------------------------------------------------------------
def test_ext_bindings_and_templates_are_accepted_for_every_binding_widget():
    ws = [{"type": "text", "x": 0, "y": 0, "w": 100, "h": 20, "text": "{ext.ical-calendar.count} / {ext.ical-calendar.next_title:>5}"},
          {"type": "number", "x": 0, "y": 20, "w": 100, "h": 20, "bind": "ext.ical-calendar.count"},
          {"type": "clock", "x": 0, "y": 40, "w": 100, "h": 20, "bind": "ext.ical-calendar.events[0].start"},
          {"type": "sparkline", "x": 0, "y": 60, "w": 100, "h": 20, "bind": "ext.ical-calendar.series"},
          {"type": "image", "x": 0, "y": 80, "w": 100, "h": 20, "bind": "ext.ical-calendar.picture"}]
    assert validate_screen(doc(ws)) == []


@pytest.mark.parametrize("ref, sid", [("ext.ical-calendar.events[0].title", "ical-calendar"), ("ext.ical-calendar.count", "ical-calendar"),
                                       ("ext.a.b", "a"), ("ext.a-b-c.k_1.x.y[3]", "a-b-c")])
def test_source_kind_knows_ext_paths(ref, sid):
    assert D.source_kind(ref) == D.EXT and D.ext_source_id(ref) == sid


@pytest.mark.parametrize("ref", ["ext", "ext.", "ext.a", "ext.A.b", "ext.a.B", "ext.a..b", "ext.-a.b", "ext.a-.b", "xext.a.b", "ext.a.1"])
def test_other_ext_like_paths_are_unknown(ref):
    assert D.source_kind(ref) is None


def test_a_binding_to_a_source_not_in_requires_sources_is_an_error():
    e = validate_screen(doc(requires=[]))
    assert has(e, "active.widgets[0].text", "needs data source 'ical-calendar' in requires_sources")
    e = validate_screen(doc(requires=["other-source"]))
    assert has(e, "needs data source 'ical-calendar'")


def test_unknown_non_ext_sources_still_fail():
    e = validate_screen(doc([{"type": "text", "x": 0, "y": 0, "w": 9, "h": 9, "text": "{extra.ical-calendar.x}"}]))
    assert has(e, "unknown source")


@pytest.mark.parametrize("value, needle", [
    ("x", "must be an array"), (["Bad_Id"], "invalid source id"), ([""], "non-empty"), ([5], "non-empty"), (["a", "a"], "duplicate"),
    ([f"s{i}" for i in range(9)], "too many")])
def test_requires_sources_rules(value, needle):
    assert has(validate_screen(doc(requires=value, active={"widgets": []})), "requires_sources", needle)


def test_requires_sources_without_bindings_is_fine_for_code_screens(tmp_path):
    d = tmp_path / "code-screen"
    d.mkdir()
    (d / "screen.py").write_text("def render(s, d, c):\n    pass\n")
    (d / "screen.json").write_text(json.dumps(doc(id="code-screen", active={"code": "screen.py", "widgets": []})))
    s = load_screen(d)
    assert s.requires_sources == [CAL] and s.bound_paths() is None


def test_bound_paths_include_the_ext_keys_so_the_engine_watches_them():
    d = doc([{"type": "text", "x": 0, "y": 0, "w": 9, "h": 9, "text": "{ext.ical-calendar.count}"},
             {"type": "clock", "x": 0, "y": 0, "w": 9, "h": 9, "bind": "ext.ical-calendar.events[0].start"}])
    from pathlib import Path
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "cal-demo"
        f.mkdir()
        (f / "screen.json").write_text(json.dumps(d))
        assert load_screen(f).bound_paths() == {"ext.ical-calendar.count", "ext.ical-calendar.events[0].start"}


def test_templates_with_hyphenated_source_ids_render():
    snap = DataSnapshot({"ext.ical-calendar.events": [{"title": "Standup"}], "ext.ical-calendar.count": 3})
    assert D.render_template("{ext.ical-calendar.events[0].title} ({ext.ical-calendar.count:02d})", snap) == "Standup (03)"
    assert D.render_template("{ext.ical-calendar.events[5].title}", snap) == D.PLACEHOLDER


# ---- the shipped example screen --------------------------------------------------------------------------------------------
def test_calendar_example_declares_its_source_and_renders_from_its_sample_data(tmp_path):
    s = load_screen(EXAMPLES / "calendar-screen")
    assert s.requires_sources == [CAL]
    out = tmp_path / "o.png"
    emulate(EXAMPLES / "calendar-screen", out)
    assert Image.open(out).size == (648, 480)


# ---- the emulator ----------------------------------------------------------------------------------------------------------------
def write(tmp_path, widgets=None, **kw):
    d = tmp_path / "cal-demo"
    d.mkdir(exist_ok=True)
    (d / "screen.json").write_text(json.dumps(doc(widgets, **kw)))
    return d


def ink(path):
    return Image.open(path).convert("L").tobytes().count(0)


def test_source_data_file_fills_ext_keys_without_network(tmp_path):
    pkg = write(tmp_path)
    data = tmp_path / "events.json"
    data.write_text(json.dumps({"events": [{"title": "WWWWWWWWWW"}]}))
    plain, filled = tmp_path / "a.png", tmp_path / "b.png"
    emulate(pkg, plain)
    emulate(pkg, filled, sources={CAL: data})
    assert ink(filled) > ink(plain)


def test_source_data_from_a_source_folder_uses_its_sample_data(tmp_path):
    pkg = write(tmp_path)
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    emulate(pkg, a, sources={CAL: EXAMPLES / CAL})
    emulate(pkg, b, sources={CAL: EXAMPLES / CAL / "sample-data.json"})
    plain = tmp_path / "plain.png"
    emulate(pkg, plain)
    assert a.read_bytes() == b.read_bytes() and ink(a) > ink(plain)


def test_the_example_screen_looks_the_same_with_flag_or_own_sample_data(tmp_path):
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    emulate(EXAMPLES / "calendar-screen", a)
    emulate(EXAMPLES / "calendar-screen", b, sources={CAL: EXAMPLES / CAL})
    assert a.read_bytes() == b.read_bytes()


def test_source_data_overrides_the_screens_own_sample_data(tmp_path):
    pkg = write(tmp_path)
    (pkg / "sample-data.json").write_text(json.dumps({"ext.ical-calendar.events": [{"title": "FROM SAMPLE WWWWWWWW"}]}))
    other = tmp_path / "e.json"
    other.write_text(json.dumps({"events": []}))
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    emulate(pkg, a)
    emulate(pkg, b, sources={CAL: other})
    assert ink(a) > ink(b)


@pytest.mark.parametrize("make, needle", [
    (lambda t: {"other": t / "e.json"}, "does not list 'other' in requires_sources"),
    (lambda t: {CAL: t / "missing.json"}, "not found"),
    (lambda t: {CAL: t / "list.json"}, "must be an object"),
    (lambda t: {CAL: t / "badkey.json"}, "must be an object whose keys"),
    (lambda t: {CAL: t / "broken.json"}, "cannot read data"),
    (lambda t: {CAL: t}, "not found")])           # a folder without sample-data.json
def test_source_data_problems_are_errors(tmp_path, make, needle):
    (tmp_path / "e.json").write_text("{}")
    (tmp_path / "list.json").write_text("[1]")
    (tmp_path / "badkey.json").write_text('{"Bad Key": 1}')
    (tmp_path / "broken.json").write_text("{")
    pkg = write(tmp_path)
    with pytest.raises(ScreenError, match=needle):
        emulate(pkg, tmp_path / "o.png", sources=make(tmp_path))


def test_cli_source_data(tmp_path, capsys):
    pkg = write(tmp_path)
    out = tmp_path / "o.png"
    assert main([str(pkg), "--out", str(out), "--source-data", f"{CAL}={EXAMPLES / CAL}"]) == 0 and out.is_file()
    assert main([str(pkg), "--out", str(out), "--source-data", f"nope={EXAMPLES / CAL}"]) == 1
    assert "requires_sources" in capsys.readouterr().err
    for bad in ("noequals", "=file", "Bad_Id=x", f"{CAL}="):
        with pytest.raises(SystemExit):
            main([str(pkg), "--source-data", bad])
    with pytest.raises(SystemExit):
        main(["--all", str(tmp_path), "--source-data", f"{CAL}={EXAMPLES / CAL}"])
