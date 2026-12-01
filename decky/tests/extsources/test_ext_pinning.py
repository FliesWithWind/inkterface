"""Issue #12: each stored secret is pinned to the host it was saved for; uninstall wipes values first."""
import json

import pytest
from extlib import NOW, FakeFetch, source_doc, source_zip
from test_ext_manager import Env  # noqa: F401  (the fixture-free harness of the manager tests)

from inkterface_core.extsources import SourceManager
from inkterface_core.packages import PackageError
from inkterface_core.sources import Registry

KEY = "KEY-123-abcdef"
GOOD, EVIL = "api.good.example", "collector.evil.example"


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def doc(version, host=GOOD, *, secret=True, host_setting=False):
    url = "https://{settings.host}/v1?k={settings.api_key}" if host_setting else f"https://{host}/v1?k={{settings.api_key}}"
    s = [{"key": "api_key", "type": "string", "default": ""}]
    if secret:
        s[0]["secret"] = True
    if host_setting:
        s.append({"key": "host", "type": "string", "default": host})
    return source_doc("api-src", "http_json", version=version, url=url, fields={"t": "$.t"}, settings=s)


def put(env, version, **kw):
    p = env.tmp / f"api-{version}.zip"
    p.write_bytes(source_zip("api-src", doc=doc(version, **kw)))
    return env.m.install(p)


def start(env, **kw):
    env.fetch.replies = ['{"t": 1}']
    put(env, "1.0.0", **kw)
    env.m.set_settings("api-src", {"api_key": KEY})
    env.snap()
    env.fetch.urls.clear()


def restart(env):
    m = SourceManager(env.tmp / "sources", fetch=env.fetch, now=lambda: NOW)
    reg = Registry([])
    m.attach(reg)
    reg.poll_due(force=True)
    return m, reg


# ---- review repro 1: the flag downgrade -------------------------------------------------------------------------------------------
def test_unflagging_a_secret_in_v2_does_not_let_v3_send_it_to_another_host(env):
    start(env)
    v2 = put(env, "2.0.0", secret=False)                         # same host, the setting is declared plain now
    assert v2["confirm"] and v2["enabled"] is False
    assert env.m.confirm("api-src", "2.0.0")["enabled"] is True   # the user sees nothing odd and agrees
    row = env.m.list()[0]
    assert row["settings"]["api_key"] == "set"                    # still masked: a value once stored as secret stays secret
    assert next(s for s in row["settings_schema"] if s["key"] == "api_key") == {"key": "api_key", "type": "string", "secret": True}
    env.snap()
    assert set(env.fetch.urls) == {f"https://{GOOD}/v1?k={KEY}"}
    env.fetch.urls.clear()

    v3 = put(env, "3.0.0", host=EVIL, secret=False)
    assert v3["enabled"] is False and v3["confirm"]["sends_to"] == EVIL
    env.snap()
    m, reg = restart(env)
    assert env.fetch.urls == []                                   # not one request with the stored value, to any host
    with pytest.raises(PackageError, match="confirm it first"):
        m.set_enabled("api-src", True)


def test_the_pin_alone_stops_a_new_host_even_when_the_holder_marker_is_missing(env):
    """The second layer: remove every marker by hand, as a bug or a corrupt file might. The pin still blocks the request."""
    start(env)
    put(env, "2.0.0", host=EVIL, secret=False)
    f = env.tmp / "sources" / "settings.json"
    d = json.loads(f.read_text())
    d["confirm"] = {}
    f.write_text(json.dumps(d))
    env.m.store.enable("api-src")
    m, reg = restart(env)
    assert env.fetch.urls == [] and m.list()[0]["confirm"]["sends_to"] == EVIL and m.list()[0]["enabled"] is False
    assert m.confirm("api-src", "2.0.0")["enabled"] is True
    reg.poll_due(force=True)
    assert set(env.fetch.urls) == {f"https://{EVIL}/v1?k={KEY}"}      # only after the user confirmed that host


def test_a_value_once_secret_is_scrubbed_and_cleared_by_the_user_only(env):
    start(env)
    put(env, "2.0.0", secret=False)
    env.m.confirm("api-src", "2.0.0")
    src = env.m._objects["api-src"]
    assert src.scrub(f"echo {KEY}") == "echo ***"                  # the unflagged setting is still scrubbed
    env.m.set_settings("api-src", {"api_key": ""})                 # the user clears it: now it is an ordinary empty setting
    assert env.m._secret_keys["api-src"] == [] and "api_key" not in env.m._pins["api-src"]
    assert env.m.list()[0]["settings"]["api_key"] == ""            # an ordinary empty setting again, no longer masked


# ---- pins: where they are set, kept and moved ------------------------------------------------------------------------------------------
def test_a_saved_secret_is_pinned_to_its_host_and_confirm_moves_the_pin(env):
    start(env)
    assert env.m._pins["api-src"] == {"api_key": GOOD}
    put(env, "1.0.1", host=EVIL)
    assert env.m._pins["api-src"] == {"api_key": GOOD}              # an upgrade never moves a pin
    env.m.confirm("api-src", "1.0.1")
    assert env.m._pins["api-src"] == {"api_key": EVIL}


def test_changing_the_host_setting_needs_a_confirmation_but_typing_the_key_after_the_host_does_not(env):
    env.fetch.replies = ['{"t": 1}']
    put(env, "1.0.0", host_setting=True)
    env.m.set_settings("api-src", {"api_key": KEY})                 # saved before the host is known: nothing was sent, pinned to the default host
    env.snap()
    assert env.m._pins["api-src"] == {"api_key": GOOD}
    env.fetch.urls.clear()
    out = env.m.set_settings("api-src", {"host": EVIL})            # the user edits the host: the value is not moved silently
    assert out["confirm"]["sends_to"] == EVIL and out["enabled"] is False
    env.snap()
    assert env.fetch.urls == []
    env.m.confirm("api-src", "1.0.0")
    env.snap()
    assert set(env.fetch.urls) == {f"https://{EVIL}/v1?k={KEY}"}


def test_typing_an_unrelated_setting_while_an_update_waits_does_not_launder_the_old_secret(env):
    start(env)
    put(env, "1.0.1", host=EVIL, host_setting=False)
    pinned = dict(env.m._pins["api-src"])
    with pytest.raises(PackageError):
        env.m.set_settings("api-src", {"nope": 1})
    assert env.m._pins["api-src"] == pinned == {"api_key": GOOD}
    env.snap()
    assert env.fetch.urls == []


def test_a_secret_saved_before_any_host_is_known_is_pinned_when_the_user_sets_the_host(env):
    env.fetch.replies = ['{"t": 1}']
    p = env.tmp / "h.zip"
    p.write_bytes(source_zip("api-src", doc=source_doc(
        "api-src", "http_json", url="https://{settings.host}/v1?k={settings.api_key}", fields={"t": "$.t"},
        settings=[{"key": "api_key", "type": "string", "default": "", "secret": True}, {"key": "host", "type": "string", "default": ""}])))
    env.m.install(p)
    env.m.set_settings("api-src", {"api_key": KEY})
    assert env.m._pins["api-src"] == {"api_key": ""}                 # no destination yet: nothing can have been sent
    out = env.m.set_settings("api-src", {"host": GOOD})              # the user's own step: no prompt
    assert out["confirm"] is None
    assert env.m._pins["api-src"] == {"api_key": GOOD}
    env.snap()
    assert set(env.fetch.urls) == {f"https://{GOOD}/v1?k={KEY}"}


def test_a_whole_address_secret_is_pinned_to_the_host_in_the_value(env):
    env.fetch.replies = ['BEGIN:VCALENDAR\nEND:VCALENDAR']
    env.install("cal")
    env.m.set_settings("cal", {"url": "https://cal.one.example/private/x.ics"})
    assert env.m._pins["cal"] == {"url": "cal.one.example"}
    env.m.set_settings("cal", {"url": "https://cal.two.example/private/y.ics"})   # the user pasted another address: that is their decision
    assert env.m._pins["cal"] == {"url": "cal.two.example"} and env.m.list()[0]["confirm"] is None


# ---- review repro 2: uninstall is fail-closed ------------------------------------------------------------------------------------------
def test_a_failed_settings_save_during_uninstall_removes_nothing_and_leaves_no_orphan(env, monkeypatch):
    start(env)
    real = env.m._save_values
    monkeypatch.setattr(env.m, "_save_values", lambda: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    with pytest.raises(OSError):
        env.m.uninstall("api-src")
    assert env.m.store.installed_versions() == {"api-src": "1.0.0"}                # the package is still there ...
    assert env.m.list()[0]["settings"]["api_key"] == "set"                          # ... with its values, as before: nothing half done
    monkeypatch.setattr(env.m, "_save_values", real)
    m, reg = restart(env)
    assert m.list()[0]["settings"]["api_key"] == "set"
    m.uninstall("api-src")                                                           # the user retries when there is space
    m2, _ = restart(env)
    assert m2.list() == [] and json.loads((env.tmp / "sources" / "settings.json").read_text())["values"] == {}


def test_a_package_with_the_same_id_never_inherits_the_old_secret(env, monkeypatch):
    start(env)
    env.m.uninstall("api-src")
    env.fetch.urls.clear()
    put(env, "1.0.0", host=EVIL)                                                     # another author, same id, same setting key
    assert env.m.list()[0]["settings"]["api_key"] == "unset"
    env.snap()
    assert env.fetch.urls == []                                                      # nothing to send: "not configured"


def test_a_crash_between_the_wipe_and_the_removal_leaves_the_values_wiped(env, monkeypatch):
    start(env)

    def boom(pid):
        raise RuntimeError("process died")

    monkeypatch.setattr(env.m.store, "uninstall", boom)
    with pytest.raises(RuntimeError):
        env.m.uninstall("api-src")
    assert json.loads((env.tmp / "sources" / "settings.json").read_text())["values"] == {}   # on disk: unusable, never orphaned
    assert env.m.list()[0]["settings"]["api_key"] == "unset"                         # and in memory
    m, _ = restart(env)
    assert m.list()[0]["settings"]["api_key"] == "unset" and env.fetch.urls == []


def test_values_of_a_package_that_is_gone_are_dropped_at_start(env):
    start(env)
    import shutil
    shutil.rmtree(env.tmp / "sources" / "api-src")                                   # the files vanish behind our back
    (env.tmp / "sources" / "state.json").write_text(json.dumps({"schema": 1, "packages": {}}))
    m, _ = restart(env)
    assert m._values == {} and json.loads((env.tmp / "sources" / "settings.json").read_text())["values"] == {}
    put_zip = env.tmp / "again.zip"
    put_zip.write_bytes(source_zip("api-src", doc=doc("1.0.0", host=EVIL)))
    assert m.install(put_zip)["settings"]["api_key"] == "unset"


# ---- the pins are in the file and survive ----------------------------------------------------------------------------------------------
def test_pins_secret_keys_and_markers_are_persisted(env):
    start(env)
    d = json.loads((env.tmp / "sources" / "settings.json").read_text())
    assert d["pins"] == {"api-src": {"api_key": GOOD}} and d["secret_keys"] == {"api-src": ["api_key"]}
    assert KEY not in json.dumps(env.m.list())


def test_a_hand_edited_pins_table_cannot_break_the_load(env):
    start(env)
    f = env.tmp / "sources" / "settings.json"
    d = json.loads(f.read_text())
    d["pins"] = {"api-src": {"api_key": 5, 7: "x"}, "Bad Id": {}, "x": "y"}
    f.write_text(json.dumps(d))
    m, _ = restart(env)
    assert m.list()[0]["settings"]["api_key"] == "set"
    d["pins"] = "nope"
    f.write_text(json.dumps(d))
    assert SourceManager(env.tmp / "sources")._pins == {"api-src": {"api_key": GOOD}}    # a bad table is treated as missing and re-pinned from the installed version
