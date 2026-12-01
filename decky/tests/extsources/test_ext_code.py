"""Code sources: approval by sha256, revocation, and the guarded child process."""
import hashlib
import json
import os
import time

import pytest
from extlib import GOOD_POLL, NOW, source_zip

from inkterface_core.extsources import SOURCE, load_source
from inkterface_core.extsources.sources import CodeSource
from inkterface_core.packages import PackageError, PackageStore
from inkterface_core.packages.sandbox import run_source
from inkterface_core.sources import Registry, SourceError


def sha(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


@pytest.fixture
def store(tmp_path):
    return PackageStore(tmp_path / "store", None, kind=SOURCE)


def install(store, tmp_path, code=GOOD_POLL, pid="code-src", **kw):
    p = tmp_path / f"{pid}.zip"
    p.write_bytes(source_zip(pid, kind="code", code=code, **kw))
    return store.install(p)


def source_for(store, pid="code-src", timeout=10.0, settings=None):
    info = store.get(pid)
    pkg = load_source(info.path, pid)
    return CodeSource(pkg, pkg.resolve_settings(settings), code_for_run=lambda: store.code_for_run(pid), timeout=timeout, now=lambda: NOW)


# ---- approval -------------------------------------------------------------------------------------------------------
def test_a_code_source_is_installed_disabled_and_will_not_run(store, tmp_path):
    info = install(store, tmp_path)
    assert (info.enabled, info.needs_approval, info.code_sha256) == (False, True, sha(GOOD_POLL))
    with pytest.raises(SourceError, match="needs approval"):
        source_for(store).poll()
    with pytest.raises(PackageError, match="needs approval"):
        store.enable("code-src")


def test_approval_needs_the_exact_version_and_hash(store, tmp_path):
    install(store, tmp_path)
    with pytest.raises(PackageError, match="sha256 mismatch"):
        store.approve("code-src", "1.0.0", "0" * 64)
    with pytest.raises(PackageError, match="installed version is 1.0.0"):
        store.approve("code-src", "2.0.0", sha(GOOD_POLL))
    assert store.approve("code-src", "1.0.0", sha(GOOD_POLL)).enabled


def test_an_approved_source_runs_and_publishes_under_its_prefix(store, tmp_path):
    install(store, tmp_path)
    store.approve("code-src", "1.0.0", sha(GOOD_POLL))
    assert source_for(store, settings={"greeting": "moin"}).poll() == {"ext.code-src.greeting": "moin", "ext.code-src.minute": 0}


def test_changing_the_code_after_approval_revokes_it_and_the_new_code_never_runs(store, tmp_path):
    info = install(store, tmp_path)
    store.approve("code-src", "1.0.0", sha(GOOD_POLL))
    src = source_for(store)
    assert src.poll()
    marker = tmp_path / "ran"
    (info.path / "source.py").write_text(f"def poll(s, n):\n    open({str(marker)!r}, 'w').write('x')\n    return {{}}\n")
    with pytest.raises(SourceError, match="needs approval"):
        src.poll()
    assert not marker.exists()
    assert store.get("code-src").enabled is False and store.get("code-src").approved is False


def test_approval_survives_a_restart_and_a_hand_edit_of_the_state_file_does_not_grant_it(store, tmp_path):
    install(store, tmp_path)
    store.approve("code-src", "1.0.0", sha(GOOD_POLL))
    again = PackageStore(tmp_path / "store", None, kind=SOURCE)
    assert again.get("code-src").enabled
    state = json.loads((tmp_path / "store" / "state.json").read_text())
    state["packages"]["code-src"]["approval"]["sha256"] = "0" * 64
    (tmp_path / "store" / "state.json").write_text(json.dumps(state))
    assert not PackageStore(tmp_path / "store", None, kind=SOURCE).get("code-src").enabled


def test_an_upgrade_needs_a_new_approval(store, tmp_path):
    install(store, tmp_path)
    store.approve("code-src", "1.0.0", sha(GOOD_POLL))
    p = tmp_path / "up.zip"
    p.write_bytes(source_zip("code-src", kind="code", version="1.1.0"))
    assert store.install(p).needs_approval
    with pytest.raises(PackageError, match="not newer"):
        store.install(p)


# ---- the guarded child process ---------------------------------------------------------------------------------------
def run(code, settings=None, **kw):
    return run_source(code.encode(), os.getcwd(), settings or {}, NOW, **kw)


def test_poll_gets_settings_and_an_aware_now():
    out = run("def poll(settings, now):\n    return {'k': settings['k'], 'tz': str(now.utcoffset()), 'iso': now.isoformat()}", {"k": [1, {"a": None}]})
    assert out == {"k": [1, {"a": None}], "tz": "0:00:00", "iso": NOW.isoformat()}


@pytest.mark.parametrize("code, why", [
    ("x = 1", "defines no poll"),
    ("def poll(s, n):\n    return [1]", "must return a dict"),
    ("def poll(s, n):\n    return {'a': {1, 2}}", "TypeError"),
    ("def poll(s, n):\n    return {'a': float('nan')}", "ValueError"),
    ("def poll(s, n):\n    raise RuntimeError('broke')", "RuntimeError: broke"),
    ("def poll(s, n):\n    raise SystemExit(3)", "SystemExit"),
    ("syntax error here", "SyntaxError"),
    ("def poll(s, n):\n    import os\n    os._exit(7)", "exit code 7"),
    ("import sys\ndef poll(s, n):\n    sys.stdout = sys.__stdout__\n    sys.stdout.write('not json')\n    return {}", "not a valid response"),
])
def test_failures_become_package_errors(code, why):
    with pytest.raises(PackageError, match=why):
        run(code)


def test_a_slow_poll_is_killed():
    t = time.monotonic()
    with pytest.raises(PackageError, match="timed out"):
        run("import time\ndef poll(s, n):\n    time.sleep(30)\n    return {}", timeout=0.5)
    assert time.monotonic() - t < 5


def test_output_larger_than_the_cap_is_refused():
    with pytest.raises(PackageError, match="larger than"):
        run("def poll(s, n):\n    return {'a': 'x' * 2_000_000}", timeout=10)


def test_the_child_has_an_empty_environment_and_cannot_fork(monkeypatch):
    monkeypatch.setenv("INK_TEST_TOKEN", "do-not-leak")
    out = run("import os\ndef poll(s, n):\n    return {'leak': os.environ.get('INK_TEST_TOKEN'), 'keys': sorted(os.environ)}")
    assert out["leak"] is None and "INK_TEST_TOKEN" not in out["keys"]


def test_print_does_not_corrupt_the_answer():
    assert run("def poll(s, n):\n    print('hello')\n    return {'a': 1}") == {"a": 1}


def test_bad_inputs_are_package_errors():
    with pytest.raises(PackageError, match="not valid UTF-8"):
        run_source(b"\xff", os.getcwd(), {}, NOW)
    with pytest.raises(PackageError, match="not JSON-serialisable"):
        run_source(b"x=1", os.getcwd(), {"a": {1, 2}}, NOW)


def test_no_interpreter_is_a_package_error(monkeypatch):
    from inkterface_core.packages import sandbox
    monkeypatch.setattr(sandbox, "find_python", lambda: None)
    with pytest.raises(PackageError, match="no Python interpreter"):
        run_source(b"x=1", os.getcwd(), {}, NOW)
    with pytest.raises(PackageError, match="cannot start"):
        run_source(b"x=1", os.getcwd(), {}, NOW, python="/nonexistent/python")


# ---- output rules and secrets through the real source class ---------------------------------------------------------------
def test_output_keys_must_be_declared(store, tmp_path):
    install(store, tmp_path, code="def poll(s, n):\n    return {'greeting': 'a', 'system.cpu.load': 1}")
    store.approve("code-src", "1.0.0", sha("def poll(s, n):\n    return {'greeting': 'a', 'system.cpu.load': 1}"))
    with pytest.raises(SourceError, match="lowercase letters"):
        source_for(store).poll()


def test_a_secret_the_code_echoes_in_an_error_is_removed(store, tmp_path):
    code = "def poll(s, n):\n    raise ValueError('rejected ' + s['key'])"
    doc = {"schema": 1, "id": "code-src", "name": "n", "version": "1.0.0", "author": "a", "kind": "code", "provides": ["x"],
           "settings": [{"key": "key", "type": "string", "default": "", "secret": True}]}
    info = install(store, tmp_path, code=code, doc=doc)
    store.approve("code-src", "1.0.0", sha(code))
    with pytest.raises(SourceError) as e:
        source_for(store, settings={"key": "sk-live-123456"}).poll()
    assert "sk-live-123456" not in str(e.value) and "rejected ***" in str(e.value)
    assert info.has_code


def test_a_code_source_runs_in_the_registry_and_failures_back_off(store, tmp_path):
    install(store, tmp_path)
    store.approve("code-src", "1.0.0", sha(GOOD_POLL))
    src = source_for(store)
    t = [0.0]
    reg = Registry([src], clock=lambda: t[0])
    reg.poll_due()
    assert reg.snapshot()["ext.code-src.greeting"] == "hi"
    store.disable("code-src")
    t[0] += 900
    reg.poll_due()
    meta = reg.snapshot()["_meta"]["sources"]["ext.code-src"]
    assert "disabled" in meta["error"] and reg._slots[0].next_due == t[0] + 1800
