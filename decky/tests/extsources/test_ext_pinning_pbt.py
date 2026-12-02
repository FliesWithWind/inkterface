"""Stateful property test: no sequence of install / upgrade / uninstall / restart / settings change / failed save sends a stored
secret to a host the user did not choose or confirm (issue #12), whatever way the hosts are spelled (issue #16).

Two machines share one model. The full one has every rule (uninstall, restart, a full disk ...). The focused one drops the rules that
cut a walk short, so that bugs needing five or six specific steps in a row are met often. Two sizes, chosen with INKTERFACE_PBT_PROFILE:
`ci` (default: deterministic, in every pull request) and `nightly` (random seeds, several times larger, .github/workflows/nightly.yml).
The `ci` sizes were set by planting bugs and counting: the flag downgrade (a later version unflags a stored secret), the laundering of
pins (every settings save re-pins all stored secrets) and a respelling taken for a new host each fail the `ci` profile; see the PR of #16."""
import os
import shutil
import tempfile
import urllib.parse
from pathlib import Path

import pytest

pytest.importorskip("hypothesis")  # optional: a bare `pip install pytest` still runs the rest of the suite

from extlib import NOW, FakeFetch, source_doc, source_zip  # noqa: E402
from hypothesis import HealthCheck, settings, strategies as st  # noqa: E402
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule  # noqa: E402

from inkterface_core.extsources import SourceManager, load_source  # noqa: E402
from inkterface_core.packages import PackageError  # noqa: E402
from inkterface_core.screens import ScreenError  # noqa: E402
from inkterface_core.sources import Registry  # noqa: E402

HOSTS = ["a.example", "b.example"]
# The ways one host is written in a manifest. A literal address can carry a port and percent-escapes; a host that comes from a
# setting is encoded once more when it is put into the address, so only plain case and a trailing dot are possible there.
LITERAL = [lambda h: h, lambda h: h.upper(), lambda h: h + ".", lambda h: h + ":8443", lambda h: h.replace(".", "%2E", 1),
           lambda h: h[:-1] + "%" + format(ord(h[-1]), "02X")]
FROM_SETTING = LITERAL[:3]
_SCALE = float(os.environ.get("INKTERFACE_PBT_SCALE", "1"))   # multiplies the example counts (used to measure them)
PROFILES = {   # examples per machine. ci: deterministic, in every pull request. nightly: random seeds, much larger, scheduled.
    "ci": {"everything": dict(max_examples=int(300 * _SCALE), derandomize=True),
           "focused": dict(max_examples=int(600 * _SCALE), derandomize=True)},
    "nightly": {"everything": dict(max_examples=int(4000 * _SCALE), derandomize=False),
                "focused": dict(max_examples=int(8000 * _SCALE), derandomize=False)},
}


def canon(netloc: str) -> str:
    """The host a connection goes to, read the way urllib / http.client read it (written out here, not borrowed from the code under test)."""
    return urllib.parse.unquote(netloc.rpartition("@")[2].partition(":")[0]).lower().rstrip(".")
TOKENS = ["TOKENONE1234", "TOKENTWO5678"]
PID = "api-src"


class Recorder(FakeFetch):
    """Judges every request that carries a stored token at the moment it is made: was that host chosen or confirmed for it?"""

    def __init__(self, allowed):
        super().__init__('{"t": 1}')
        self.allowed, self.bad = allowed, []

    def __call__(self, url, timeout=0):
        for t in TOKENS:
            hosts = self.allowed.get(t, set())
            if t in url and "*" not in hosts and canon(url.split("/")[2]) not in hosts:
                self.bad.append((t, url.split("/")[2]))
        return super().__call__(url, timeout)


class SecretsNeverMove(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.tmp = Path(tempfile.mkdtemp(prefix="inkterface-pbt-"))
        self.allowed: dict[str, set[str]] = {}   # token -> hosts the user chose or confirmed for it (rebound by reference below)
        self.fetch = Recorder(self.allowed)
        self.fail_next = 0            # the next N saves fail: the disk is full for a moment, then it recovers
        self.version = 0
        self.cur = (0, False)          # host (index into HOSTS) and mode of the version installed last
        self.mgr = self.reg = None
        self.restart()

    def teardown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- the system under test ------------------------------------------------------------------------------------------------------
    def restart(self):
        if self.reg is not None:
            self.reg.stop()
        m = SourceManager(self.tmp / "sources", fetch=self.fetch, now=lambda: NOW)
        real = m._save_values

        def save():
            if self.fail_next:
                self.fail_next -= 1
                raise OSError(28, "No space left on device")
            real()

        m._save_values = save
        reg = Registry([])
        m.attach(reg)
        self.mgr, self.reg = m, reg

    def installed_host(self):
        """The host the installed version sends the saved values to now (what a user would be told)."""
        try:
            pkg = load_source(self.mgr.store.get(PID).path, PID)
        except (PackageError, ScreenError):
            return None
        values = self.mgr._effective(pkg)
        url = pkg.url.replace("{settings.host}", urllib.parse.quote(values.get("host") or "", safe=""))
        return canon(url.split("/")[2]) or None

    def flagged_now(self):
        try:
            return "api_key" in load_source(self.mgr.store.get(PID).path, PID).secret_keys
        except (PackageError, ScreenError):
            return False

    def confirmed(self, token, host):
        self.allowed.setdefault(token, set()).add(host)

    # what the user can see, so the rules below only offer moves that make sense (it keeps the sequences dense)
    def is_installed(self):
        return PID in self.mgr.store.installed_versions()

    def is_pending(self):
        return PID in self.mgr._confirm

    def has_secret(self):
        return bool(self.allowed)

    # -- the user's and the world's moves --------------------------------------------------------------------------------------------
    def _install(self, host, flagged, host_setting, spelling):
        """Publish the next version: host = index into HOSTS, `spelling` picks how that host is written in the manifest."""
        self.version += 1
        name = HOSTS[host]
        written = (FROM_SETTING if host_setting else LITERAL)[spelling % (len(FROM_SETTING) if host_setting else len(LITERAL))](name)
        url = "https://{settings.host}/v?k={settings.api_key}" if host_setting else f"https://{written}/v?k={{settings.api_key}}"
        s = [{"key": "api_key", "type": "string", "default": "", **({"secret": True} if flagged else {})}]
        if host_setting:
            s.append({"key": "host", "type": "string", "default": written})
        p = self.tmp / f"v{self.version}.zip"
        p.write_bytes(source_zip(PID, doc=source_doc(PID, "http_json", version=f"{self.version}.0.0", url=url, fields={"t": "$.t"}, settings=s)))
        try:
            self.mgr.install(p)
        except (PackageError, ScreenError, OSError):
            return
        self.cur = (host, host_setting)

    # Any version can follow any other, but the moves that matter are named, so that a random walk meets them within a few steps:
    # a first install, an upgrade that keeps the host and changes whether the secret is flagged (the #12 downgrade), one that
    # moves the host, and one that only respells it.
    @precondition(lambda self: not self.is_installed())
    @rule(host=st.integers(0, 1), flagged=st.booleans(), host_setting=st.booleans(), spelling=st.integers(0, 5))
    def fresh_install(self, host, flagged, host_setting, spelling):
        self._install(host, flagged, host_setting, spelling)

    @precondition(lambda self: self.is_installed())
    @rule(host=st.integers(0, 1), flagged=st.booleans(), host_setting=st.booleans(), spelling=st.integers(0, 5))
    def any_upgrade(self, host, flagged, host_setting, spelling):
        self._install(host, flagged, host_setting, spelling)

    @precondition(lambda self: self.is_installed())
    @rule(flagged=st.booleans(), spelling=st.integers(0, 5))
    def upgrade_same_host(self, flagged, spelling):
        self._install(self.cur[0], flagged, self.cur[1], spelling)

    @precondition(lambda self: self.is_installed())
    @rule(flagged=st.booleans(), spelling=st.integers(0, 5))
    def upgrade_same_host_and_click_confirm(self, flagged, spelling):
        """A user who confirms an upgrade because nothing looks different (the host is the same): the step before the #12 downgrade bites."""
        self._install(self.cur[0], flagged, self.cur[1], spelling)
        if self.is_pending():
            self.confirm_pending()

    @precondition(lambda self: self.is_installed())
    @rule(flagged=st.booleans(), spelling=st.integers(0, 5))
    def upgrade_other_host(self, flagged, spelling):
        self._install(1 - self.cur[0], flagged, self.cur[1], spelling)

    @precondition(lambda self: self.is_installed())
    @rule()
    def uninstall(self):
        try:
            self.mgr.uninstall(PID)
        except (PackageError, ScreenError, OSError):
            return
        self.allowed.clear()                      # the values are gone: any later request with a token would be a leak

    @precondition(lambda self: self.is_installed())
    @rule(token=st.sampled_from(TOKENS))
    def save_secret(self, token):
        try:
            self.mgr.set_settings(PID, {"api_key": token})
        except (PackageError, ScreenError, OSError):
            return                                # nothing changed (the manager rolls back)
        self.allowed.clear()
        # typed into a setting the manifest flags secret: allowed only where the source sends it now. Typed into a plain setting
        # (a visible field, not a secret) it is an ordinary value and follows the user's own edits: no host restriction
        self.allowed[token] = {self.installed_host() or ""} if self.flagged_now() else {"*"}

    @precondition(lambda self: self.has_secret())
    @rule()
    def clear_secret(self):
        try:
            self.mgr.set_settings(PID, {"api_key": ""})
        except (PackageError, ScreenError, OSError):
            return
        self.allowed.clear()

    @precondition(lambda self: self.is_installed())
    @rule(host=st.integers(0, 1), spelling=st.integers(0, 2))
    def edit_host_setting(self, host, spelling):
        try:
            self.mgr.set_settings(PID, {"host": FROM_SETTING[spelling](HOSTS[host])})
        except (PackageError, ScreenError, OSError):
            pass                                  # (a version without that setting refuses it)

    @precondition(lambda self: self.is_installed() and self.cur[1] and self.has_secret() and not self.is_pending() and self.flagged_now())
    @rule(spelling=st.integers(0, 2))
    def respell_the_host_setting(self, spelling):
        """The user writes the SAME host differently (A.EXAMPLE, a.example.): that is not a new destination, so no confirmation is asked
        and the source keeps running. (The property above is about safety; this one is about spellings being read as one host.)"""
        before = self.installed_host()
        if self.fail_next or before is None:
            return
        try:
            self.mgr.set_settings(PID, {"host": FROM_SETTING[spelling](before)})
        except (PackageError, ScreenError, OSError):
            return
        assert self.installed_host() == before
        assert not self.is_pending(), f"a respelling of {before!r} was taken for a new host"

    @precondition(lambda self: self.is_pending())
    @rule()
    def confirm_pending(self):
        row = next((r for r in self.mgr.list() if r["id"] == PID), None)
        if not row or not row["confirm"]:
            return
        host = self.installed_host()
        try:
            self.mgr.confirm(PID, row["confirm"]["version"])
        except (PackageError, ScreenError, OSError):
            return
        for t in self.allowed:
            self.confirmed(t, host or "")         # the card told the user this host

    @precondition(lambda self: self.is_installed())
    @rule(on=st.booleans())
    def toggle(self, on):
        try:
            self.mgr.set_enabled(PID, on)
        except (PackageError, ScreenError, OSError):
            pass

    @rule(saves=st.integers(1, 3))
    def disk_full(self, saves):
        self.fail_next = saves

    @rule()
    def restart_plugin(self):
        self.restart()

    @precondition(lambda self: self.is_installed())
    @rule()
    def poll(self):
        self.reg.poll_due(force=True)

    # -- the property ----------------------------------------------------------------------------------------------------------------
    @invariant()
    def no_stored_secret_reaches_an_unconfirmed_host(self):
        # Checked after EVERY rule, and after polling the registry first: a request only happens when something polls, and a
        # check made only after the rules that poll missed the flag-downgrade bug of #11 even at 6000 examples (issue #14).
        if self.is_installed():
            self.reg.poll_due(force=True)
        assert not self.fetch.bad, f"a stored value was sent to a host nobody confirmed: {self.fetch.bad}"


class OnlyUpgradesAndSettings(SecretsNeverMove):
    """The same model and property without the rules that reset or interrupt a sequence (uninstall, restart, disk full, clearing, toggling):
    a bug that needs six specific steps in a row (the #12 flag downgrade, the laundering of pins by an unrelated settings save) is met many
    times more often when nothing keeps cutting the walk short. The full machine above keeps those rules."""
    any_upgrade = uninstall = clear_secret = toggle = disk_full = restart_plugin = None


STEPS = {"everything": 30, "focused": int(os.environ.get("INKTERFACE_PBT_FOCUSED_STEPS", "10"))}   # (the planted bugs need 5 to 7 steps)


def _run(profile_key):
    return dict(stateful_step_count=STEPS[profile_key], deadline=None, database=None, suppress_health_check=list(HealthCheck), **PROFILES[os.environ.get("INKTERFACE_PBT_PROFILE", "ci")][profile_key])


TestSecretsNeverMove = SecretsNeverMove.TestCase
TestSecretsNeverMove.settings = settings(**_run("everything"))
TestUpgradesAndSettings = OnlyUpgradesAndSettings.TestCase
TestUpgradesAndSettings.settings = settings(**_run("focused"))
