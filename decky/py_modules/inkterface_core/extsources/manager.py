"""Installed data sources: the package store, their settings (secrets included) and their place in the running registry.

    <root>/state.json            enabled flags and code approvals (PackageStore, kind=SOURCE)
    <root>/<id>/<version>/       one installed package
    <root>/settings.json         {"schema": 1, "values": {"<id>": {key: value}}}, mode 0600: it can hold secrets

Secret setting values never leave this module: `view()` answers "set" / "unset" for them, error texts are scrubbed
by `ExtSource`, and values only reach the source object that needs them. See docs/source-packages.md.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import tempfile
import threading
from pathlib import Path

from ..packages import PackageError, PackageStore
from ..packages.fetch import urllib_fetch as package_fetch
from ..packages.sandbox import SOURCE_TIMEOUT_S
from ..screens import ScreenError
from ..screens.schema import ID_RE, resolve_settings
from .fetch import https_fetch
from .hosts import HostError, host_of_url
from .manifest import SOURCE, SourcePackage, load_source
from .sources import ExtSource, NotConfigured, build_source, expand

log = logging.getLogger(__name__)
SETTINGS_FILE = "settings.json"
MAX_ENABLED = 16
MAX_VALUE_CHARS = 2000


def _write_private(path: Path, doc: dict) -> None:
    """Atomic and 0600 from the first byte, like host.json: the file can hold secret values."""
    os.makedirs(path.parent, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _resolved_host(pkg: SourcePackage, values: dict) -> str | None:
    """The normalised host a declarative source's request goes to with these values; None when it would make no request (a setting
    is empty). Raises HostError when the address has no usable host: nothing may be sent then."""
    if pkg.kind == "code":
        return None
    try:
        url = expand(pkg.url, values, whole=True)
    except NotConfigured:
        return None
    return host_of_url(url)


def _url_keys(pkg: SourcePackage) -> set[str]:
    """The settings that end up in the request address."""
    return set(re.findall(r"\{settings\.([a-z][a-z0-9_]*)", pkg.url))


def _destination(pkg: SourcePackage, values: dict) -> str:
    """Where a declarative source sends its saved settings, for the user to read: the normalised host of its address (the same
    value that is pinned and that the request is checked against), built with the saved NON-secret settings; when the host comes
    from a secret setting, or from a setting that is not set, it says so. The port and the path are not part of it."""
    if pkg.kind == "code":
        return "wherever its code sends them, with the settings you saved (secrets included)"
    secrets = set(pkg.secret_keys)
    url = pkg.url
    whole = url.startswith("{")
    auth = url if whole else url.split("://", 1)[1].split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "@" in auth:
        return "an address whose host cannot be used"        # user:password@host is refused (hosts.py), whatever the part after it says
    keys = re.findall(r"\{settings\.([a-z][a-z0-9_]*)", auth)
    for k in keys:
        if k in secrets:
            return f"a host taken from its secret “{k}” setting, which cannot be shown"
        if values.get(k) in (None, ""):
            return f"a host built from its “{k}” setting, which is not set yet"
    try:
        built = expand(url if whole else "https://" + auth, values, whole=True)
        return host_of_url(built)
    except (NotConfigured, HostError):
        return "an address whose host cannot be used"


class SourceManager:
    def __init__(self, root: str | Path, *, fetch=https_fetch, package_fetch=package_fetch, now=None,
                 code_timeout: float = SOURCE_TIMEOUT_S, python: str | None = None):
        self.root = Path(root)
        self.store = PackageStore(self.root, None, kind=SOURCE, fetch=package_fetch)
        self._fetch, self._now, self._code_timeout, self._python = fetch, now, code_timeout, python
        self._lock = threading.RLock()
        self._registry = None
        self._live: dict[str, tuple] = {}            # id -> signature of the source object in the registry
        self._objects: dict[str, ExtSource] = {}
        self._errors: dict[str, str] = {}            # id -> why it is enabled but not running
        self._values, self._confirm, self._secret_keys, self._pins = self._load_values()
        self._prune_orphans()
        self._pin_legacy()

    # -- settings file ------------------------------------------------------------------------------------
    def _load_values(self) -> tuple[dict[str, dict], dict[str, dict], dict[str, list], dict[str, dict]]:
        f = self.root / SETTINGS_FILE
        try:
            doc = json.loads(f.read_text("utf-8"))
            values = doc["values"]
            if not isinstance(values, dict):
                raise ValueError("'values' is not an object")
        except FileNotFoundError:
            return {}, {}, {}, {}
        except (OSError, ValueError, KeyError, TypeError):   # the text is not logged: it may hold a secret
            log.error("%s unreadable; starting without saved source settings, old file kept as %s.bad", f, SETTINGS_FILE)
            try:
                f.replace(f.with_name(SETTINGS_FILE + ".bad"))
            except OSError:
                pass
            return {}, {}, {}, {}
        pins = doc.get("pins")
        pins = {k: {a: b for a, b in v.items() if isinstance(a, str) and isinstance(b, str)} for k, v in pins.items()
                if isinstance(k, str) and isinstance(v, dict)} if isinstance(pins, dict) else {}
        keys = doc.get("secret_keys")
        keys = {k: [x for x in v if isinstance(x, str)] for k, v in keys.items() if isinstance(k, str) and isinstance(v, list)} if isinstance(keys, dict) else {}
        confirm = doc.get("confirm")
        confirm = {k: {"from": str(v.get("from", "")), "version": str(v.get("version", ""))} for k, v in confirm.items()
                   if isinstance(k, str) and ID_RE.fullmatch(k) and isinstance(v, dict)} if isinstance(confirm, dict) else {}
        return {k: dict(v) for k, v in values.items() if isinstance(k, str) and ID_RE.fullmatch(k) and isinstance(v, dict)}, confirm, keys, pins

    def _save_values(self) -> None:
        _write_private(self.root / SETTINGS_FILE, {"schema": 1, "values": self._values, "confirm": self._confirm,
                                                  "secret_keys": self._secret_keys, "pins": self._pins})

    def _snapshot(self):
        return copy.deepcopy((self._values, self._confirm, self._secret_keys, self._pins))

    def _restore(self, snap) -> None:
        self._values, self._confirm, self._secret_keys, self._pins = copy.deepcopy(snap)

    def _prune_orphans(self) -> None:
        """Saved values of a package that is not installed belong to nobody: a later package with the same id must not inherit them."""
        installed = set(self.store.installed_versions())
        dirty = False
        for table in (self._values, self._confirm, self._secret_keys, self._pins):
            for pid in [k for k in table if k not in installed]:
                del table[pid]
                dirty = True
        if dirty:
            try:
                self._save_values()
            except OSError:
                log.error("could not remove the saved settings of packages that are gone")   # pruned in memory; pruned again at the next start

    def _all_secret_keys(self, pid: str, pkg: SourcePackage) -> set[str]:
        """Settings that hold secrets: what the manifest flags plus what was ever stored as secret. A later version cannot unflag one."""
        return set(pkg.secret_keys) | set(self._secret_keys.get(pid, ()))

    def _pin(self, pid: str, pkg: SourcePackage, keys) -> None:
        """Pin the stored values of `keys` to the host the source sends them to now ("" when it has no host yet: nothing was sent)."""
        host = _resolved_host(pkg, self._effective(pkg)) or ""       # HostError: the caller refuses, nothing is pinned
        pins = self._pins.setdefault(pid, {})
        for k in keys:
            pins[k] = host

    def _violations(self, pid: str, pkg: SourcePackage) -> list[str]:
        """Stored secrets this source would send to a host they were not pinned to. Whatever the manifest says about them."""
        host = _resolved_host(pkg, self._effective(pkg))           # HostError: the caller keeps the source off
        if host is None:
            return []
        stored = {k for k in self._all_secret_keys(pid, pkg) if self._values.get(pid, {}).get(k)}
        return sorted(k for k in stored & _url_keys(pkg) if self._pins.get(pid, {}).get(k) != host)

    def _host_allowed(self, pid: str, pkg: SourcePackage):
        """The check a source makes right before each request: every stored secret in its address is pinned to exactly that host."""
        def ok(host: str) -> bool:
            stored = {k for k in self._all_secret_keys(pid, pkg) if self._values.get(pid, {}).get(k)}
            return all(self._pins.get(pid, {}).get(k) == host for k in stored & _url_keys(pkg))
        return ok

    def _pin_legacy(self) -> None:
        """Settings files from before pins existed: trust the installed version once and pin to where it sends them now."""
        dirty = False
        for pid in self.store.installed_versions():
            if pid in self._confirm or not self._values.get(pid):
                continue
            try:
                pkg = load_source(self.store.get(pid).path, pid)
            except (ScreenError, PackageError):
                continue
            keys = self._all_secret_keys(pid, pkg)
            todo = [k for k in keys if self._values[pid].get(k) and k not in self._pins.get(pid, {})]
            if todo or (keys - set(self._secret_keys.get(pid, ()))):
                try:
                    self._pin(pid, pkg, todo)
                except HostError:
                    continue                          # no usable host: sync keeps the source off, there is nothing to pin
                self._secret_keys[pid] = sorted(keys)
                dirty = True
        if dirty:
            try:
                self._save_values()
            except OSError:
                log.error("could not record where saved settings are sent")

    def _effective(self, pkg: SourcePackage) -> dict:
        """Defaults overlaid with the saved values. A saved value that no longer fits the (upgraded) schema is ignored."""
        saved = self._values.get(pkg.id, {})
        try:
            return pkg.resolve_settings(saved)
        except ScreenError:
            ok = {}
            for k, v in saved.items():
                try:
                    resolve_settings(pkg.settings, {k: v})
                    ok[k] = v
                except ScreenError:
                    pass
            return pkg.resolve_settings(ok)

    # -- registry -----------------------------------------------------------------------------------------
    def attach(self, registry) -> None:
        """Use `registry` from now on (also when the plugin swaps it for a new one) and put every enabled source in it."""
        with self._lock:
            self._registry, self._live, self._objects = registry, {}, {}
            self.sync()

    def _signature(self, info, pkg: SourcePackage) -> tuple:
        return (info.version, info.code_sha256, json.dumps(self._effective(pkg), sort_keys=True))

    def sync(self) -> None:
        """Make the registry match the store: start sources that are on, drop the ones that are off, rebuild changed ones."""
        with self._lock:
            reg = self._registry
            if reg is None:
                return
            wanted, errors = {}, {}
            for info in self.store.list():
                if info.enabled and info.id not in self._confirm:   # a pending confirmation wins over the store's flag
                    try:
                        pkg = load_source(info.path, info.id)
                    except (ScreenError, PackageError) as e:
                        errors[info.id] = "; ".join(e.errors)
                        continue
                    try:
                        violations = self._violations(info.id, pkg)
                    except HostError as e:
                        errors[info.id] = f"not started: {e}"        # fail closed: no host, no request
                        continue
                    if violations:
                        # a stored secret would go to a host it was not saved for: the source waits for the user, whatever its manifest says
                        self._confirm[info.id] = {"from": info.version, "version": ""}
                        try:
                            self._save_values()
                        except OSError:
                            log.error("could not record the pending confirmation of %s (it stays off until restart)", info.id)
                        continue
                    wanted[info.id] = (info, pkg)
            for pid in list(self._live):
                if pid not in wanted or self._live[pid] != self._signature(*wanted[pid]):
                    reg.remove(f"ext.{pid}")
                    del self._live[pid], self._objects[pid]
            self._errors = errors
            for pid, (info, pkg) in wanted.items():
                if pid in self._live:
                    continue
                if len(self._live) >= MAX_ENABLED:
                    self._errors[pid] = f"not started: at most {MAX_ENABLED} data sources can run at once"
                    continue
                try:
                    src = build_source(pkg, self._effective(pkg), fetch=self._fetch, now=self._now,
                                       secret_keys=self._all_secret_keys(pid, pkg), host_ok=self._host_allowed(pid, pkg),
                                       **({"code_for_run": (lambda p=pid: self.store.code_for_run(p)),
                                           "timeout": self._code_timeout, "python": self._python} if pkg.kind == "code" else {}))
                    reg.add(src)
                except Exception as e:  # noqa: BLE001 - a source that cannot start must not stop the others
                    self._errors[pid] = f"{type(e).__name__}: {e}"[:300]
                    continue
                self._live[pid], self._objects[pid] = self._signature(info, pkg), src

    # -- reading ------------------------------------------------------------------------------------------
    def view(self, info, pkg: SourcePackage | None = None) -> dict:
        """What the UI may see. Secret setting values become "set" / "unset"."""
        d = {"id": info.id, "name": info.name, "version": info.version, "author": info.author, "description": info.description,
             "enabled": info.enabled, "has_code": info.has_code, "code_sha256": info.code_sha256, "approved": info.approved,
             "needs_approval": info.needs_approval, "confirm": None, "kind": None, "interval": None, "provides": [], "settings_schema": [],
             "settings": {}, "missing_settings": [], "error": None, "warning": None}
        try:
            pkg = pkg or load_source(info.path, info.id)
        except ScreenError as e:
            d["error"] = e.errors[0]
            return d
        values = self._effective(pkg)
        secrets = self._all_secret_keys(info.id, pkg)
        if info.id in self._confirm:
            c = self._confirm[info.id]
            d["confirm"] = {"from": c["from"], "version": c["version"] or info.version, "sends_to": _destination(pkg, values)}
            d["enabled"] = False                    # whatever the store says: a source that waits for confirmation does not run
        d.update(kind=pkg.kind, interval=pkg.interval, provides=list(pkg.provides),
                 settings_schema=[{**{k: v for k, v in s.items() if k != "default"}, "secret": True} if s["key"] in secrets
                                  else dict(s) for s in pkg.settings],
                 settings={k: (("set" if v else "unset") if k in secrets else v) for k, v in values.items()})
        if pkg.kind != "code":
            try:
                expand(pkg.url, values, whole=True)
            except NotConfigured as e:
                d["missing_settings"] = e.keys
        src = self._objects.get(info.id)
        d["error"] = self._errors.get(info.id) or (src.last_error if src else None)
        d["warning"] = src.warning if src else None
        return d

    def list(self) -> list[dict]:
        with self._lock:
            return [self.view(i) for i in self.store.list()]

    def missing_for(self, ids) -> list[dict]:
        """Which of the data source ids a screen requires cannot supply data now: [{"id", "reason"}]."""
        with self._lock:
            have = {i.id: i for i in self.store.list()}
        out = []
        for sid in ids:
            i = have.get(sid)
            if i is None:
                out.append({"id": sid, "reason": "not installed"})
            elif i.needs_approval:
                out.append({"id": sid, "reason": "needs approval"})
            elif sid in self._confirm:
                out.append({"id": sid, "reason": "needs confirmation"})
            elif not i.enabled:
                out.append({"id": sid, "reason": "disabled"})
        return out

    # -- changing -----------------------------------------------------------------------------------------
    def _enabled_count(self) -> int:
        return sum(1 for i in self.store.list() if i.enabled and i.id not in self._confirm)

    def _secret_holders(self) -> dict[str, str]:
        """{id: installed version} of the installed sources that have a secret value saved.

        Built from the stored values, not from the installed packages: one that no longer loads (a corrupt file, a stricter
        validator in a later release) must not drop out, or its upgrade would send the saved secret to a new host unasked.
        Which keys are secret was recorded when they were saved; with no record every non-empty saved value counts."""
        installed = self.store.installed_versions()
        out = {}
        for pid, vals in self._values.items():
            keys = self._secret_keys.get(pid)
            if pid in installed and any(vals.get(k) for k in (keys if keys is not None else vals)):
                out[pid] = installed[pid]
        return out

    def install(self, source) -> dict:
        """Install or upgrade. An upgrade of a declarative source that has a saved secret is installed OFF until the user
        confirms: a new version may send the saved address or key somewhere else, and nothing else would tell them."""
        with self._lock:
            # Fail closed: the marker is on disk BEFORE the new version exists, for every source that holds a secret (the id is
            # not known before the zip is read). A full disk or a crash at any later step then leaves the upgraded source
            # not running; `sync()` never runs a source with a pending confirmation, whatever the store says.
            holders = self._secret_holders()
            marked = {pid: {"from": v, "version": ""} for pid, v in holders.items()}
            before = dict(self._confirm)
            self._confirm.update(marked)
            if marked:
                try:
                    self._save_values()
                except BaseException:
                    self._confirm = before
                    raise
            try:
                info = self.store.install(source)
            except BaseException:
                self._confirm = before            # nothing was installed: take the markers back (best effort; a stale one only stops a source)
                if marked:
                    try:
                        self._save_values()
                    except OSError:
                        log.error("could not clear the pending confirmations after a failed install")
                raise
            upgraded = info.id in holders and not info.has_code   # a code source asks for a new approval anyway
            self._confirm = {k: v for k, v in self._confirm.items() if k not in marked or (k == info.id and upgraded)}
            if upgraded:
                self._confirm[info.id] = {"from": holders[info.id], "version": info.version}
            try:
                if marked:
                    self._save_values()
                if upgraded:
                    self.store.disable(info.id)
            except BaseException:
                self._confirm = {**before, **marked}   # the markers on disk stay: closed
                raise
            self._drop_stale_values(info)
            self.sync()
            return self.view(self.store.get(info.id))

    def _drop_stale_values(self, info) -> None:
        pkg = load_source(info.path, info.id)
        saved = self._values.get(pkg.id)
        if saved:
            keep = self._effective(pkg)
            self._values[pkg.id] = {k: v for k, v in saved.items() if k in keep and keep[k] == v}
            kept = set(self._values[pkg.id])
            # what was stored as secret stays secret (a version cannot unflag it); records of values that are gone go with them
            self._secret_keys[pkg.id] = sorted((set(self._secret_keys.get(pkg.id, ())) | set(pkg.secret_keys)) & (kept | set(pkg.secret_keys)))
            self._pins[pkg.id] = {k: h for k, h in self._pins.get(pkg.id, {}).items() if k in kept}
            self._save_values()

    def _check_confirmed(self, pid: str) -> None:
        if pid in self._confirm:
            c = self._confirm[pid]
            try:
                pkg = load_source(self.store.get(pid).path, pid)
                where = _destination(pkg, self._effective(pkg))
            except (ScreenError, PackageError):
                where = "an address it sets"
            raise PackageError(f"{pid}: updated from {c['from']} to {c['version']} and it will send your saved settings to {where}; "
                               "confirm it first")

    def confirm(self, pid: str, version: str) -> dict:
        """The user saw where the updated source sends their saved settings and agreed. Turns it on."""
        with self._lock:
            c = self._confirm.get(pid)
            if c is None:
                raise PackageError(f"{pid}: nothing to confirm")
            installed = c["version"] or self.store.get(pid).version
            if version != installed:
                raise PackageError(f"{pid}: the installed version is {installed}, not {version}")
            if self._enabled_count() >= MAX_ENABLED:
                raise PackageError(f"at most {MAX_ENABLED} data sources can be on at once")
            snap = self._snapshot()
            del self._confirm[pid]
            try:
                pkg = load_source(self.store.get(pid).path, pid)
                stored = [k for k in self._all_secret_keys(pid, pkg) if self._values.get(pid, {}).get(k)]
                try:
                    self._pin(pid, pkg, stored)      # the user saw where they go (the card says it): that is where they are pinned now
                except HostError as e:
                    raise PackageError(f"{pid}: cannot confirm: {e}") from None
                self._save_values()
                info = self.store.enable(pid)
            except BaseException:
                self._restore(snap)
                raise
            self.sync()
            return self.view(info)

    def set_enabled(self, pid: str, enabled: bool) -> dict:
        with self._lock:
            if enabled:
                self._check_confirmed(pid)
            if enabled and not self.store.get(pid).enabled and self._enabled_count() >= MAX_ENABLED:
                raise PackageError(f"at most {MAX_ENABLED} data sources can be on at once")
            info = self.store.enable(pid) if enabled else self.store.disable(pid)
            self.sync()
            return self.view(info)

    def approve(self, pid: str, version: str, sha256: str) -> dict:
        with self._lock:
            if not self.store.get(pid).enabled and self._enabled_count() >= MAX_ENABLED:
                raise PackageError(f"at most {MAX_ENABLED} data sources can be on at once")
            info = self.store.approve(pid, version, sha256)
            self.sync()
            return self.view(info)

    def uninstall(self, pid: str) -> None:
        with self._lock:
            # Fail closed: the saved values go first. If the save fails nothing is removed; if the package removal fails the
            # values are already gone. Either way no value is left behind for a later package with the same id.
            snap = self._snapshot()
            had = any([t.pop(pid, None) is not None for t in (self._values, self._confirm, self._secret_keys, self._pins)])   # (a list: every table)
            try:
                if had:
                    self._save_values()
                self.store.uninstall(pid)
            except BaseException:
                if had and not self._saved_is_wiped(pid):
                    self._restore(snap)              # the wipe did not reach the disk: memory must match it
                raise
            self.sync()

    def _saved_is_wiped(self, pid: str) -> bool:
        """True when the file on disk no longer holds values for `pid` (so memory must not bring them back)."""
        try:
            return pid not in json.loads((self.root / SETTINGS_FILE).read_text("utf-8")).get("values", {})
        except (OSError, ValueError):
            return False

    def set_settings(self, pid: str, patch) -> dict:
        """Change some settings. A secret set to "" is deleted. Raises PackageError; its text holds no setting value."""
        with self._lock:
            info = self.store.get(pid)
            try:
                pkg = load_source(info.path, pid)
            except ScreenError as e:
                raise PackageError(e.errors) from None
            if not isinstance(patch, dict) or not patch:
                raise PackageError("settings must be a non-empty object")
            try:
                resolve_settings(pkg.settings, patch)
            except ScreenError as e:
                raise PackageError(e.errors) from None
            for k, v in patch.items():
                if isinstance(v, str) and (len(v) > MAX_VALUE_CHARS or any(ord(c) < 32 or ord(c) == 127 for c in v)):
                    raise PackageError(f"settings.{k}: must be text of at most {MAX_VALUE_CHARS} characters without control characters")
            snap = self._snapshot()
            mine = dict(self._values.get(pid, {}))
            recorded = set(self._secret_keys.get(pid, ())) | set(pkg.secret_keys)
            pins = dict(self._pins.get(pid, {}))
            typed = set()                                 # secrets the user is entering now: pinned to where the source sends them now
            for k, v in patch.items():
                if k in recorded and v == "":
                    mine.pop(k, None)
                    recorded.discard(k)
                    pins.pop(k, None)
                else:
                    mine[k] = v
                    if k in recorded:
                        typed.add(k)
            self._values[pid] = mine
            self._secret_keys[pid] = sorted(recorded)
            self._pins[pid] = pins
            if pid not in self._confirm:                  # (a value never pinned has never been sent anywhere; not while an update waits)
                typed |= {k for k in recorded if mine.get(k) and pins.get(k) == ""}
            try:
                if typed:
                    self._pin(pid, pkg, typed)
                self._save_values()
            except HostError as e:
                self._restore(snap)
                raise PackageError(f"settings: {e} (an address must be https:// with a plain host name or address)") from None
            except OSError:
                self._restore(snap)
                raise
            self.sync()
            return self.view(info, pkg)
