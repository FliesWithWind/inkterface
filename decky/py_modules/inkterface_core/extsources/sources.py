"""Registry sources built from data source packages. See docs/source-packages.md.

`ExtSource` is the one place that makes a package source safe for the registry:
  * every key is published as `ext.<id>.<key>` and only keys listed in the manifest's `provides` are accepted,
  * a poll's output is JSON, at most MAX_OUTPUT_BYTES, with keys `[a-z][a-z0-9_]*`,
  * every error text has the package's secret setting values removed (raw and percent-encoded).
The subclasses only produce the raw dict: HttpJsonSource, IcalSource (declarative, no package code) and CodeSource.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import urllib.parse
from collections.abc import Callable

from .. import tz as tzmod
from ..packages.extract import PackageError
from ..packages.sandbox import SOURCE_TIMEOUT_S, run_source
from ..screens import data as D
from ..screens.schema import KEY_RE
from ..sources.base import Source, SourceError
from ..sources.netfetch import FetchError
from ..sources.timesrc import _local_tzname
from . import jsonpath
from .fetch import DEFAULT_TIMEOUT_S, https_fetch
from .hosts import HostError, host_of_url, with_host
from .ical import IcalError, parse_ical
from .manifest import SourcePackage

log = logging.getLogger(__name__)
PREFIX = "ext."
MAX_OUTPUT_BYTES = 64 * 1024
MAX_URL_CHARS = 2000
REDACTED = "***"
MIN_PIECE = 16   # shortest path segment / query of a secret address that is removed on its own


def _token_like(piece: str, floor: int) -> bool:
    """A piece of an address that is probably a token and not a word: long, or with a digit, or in mixed case."""
    return len(piece) >= MIN_PIECE or (len(piece) >= floor and any(c.isdigit() for c in piece)) or (
        len(piece) >= 8 and piece != piece.lower() and piece != piece.upper())


def secret_forms(secret: str) -> list[str]:
    """The ways a library or a server is likely to echo `secret`: as is, percent-encoded (two ways), form-encoded, JSON-escaped,
    base64 (standard and URL-safe), and, when it is an address, its path, query and long path segments (the token part).
    Longest first, so a form that contains another is removed whole. NOT a defence against code that wants to leak."""
    forms = {secret, urllib.parse.quote(secret, safe=""), urllib.parse.quote(secret, safe="/:"), urllib.parse.quote_plus(secret),
             json.dumps(secret)[1:-1]}
    raw = secret.encode("utf-8", "replace")
    forms |= {base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode(), base64.b64encode(raw).decode().rstrip("="),
              base64.urlsafe_b64encode(raw).decode().rstrip("=")}
    if "://" in secret:
        try:
            u = urllib.parse.urlsplit(secret)
        except ValueError:
            u = None
        if u is not None:
            # the token part of an address, but not ordinary words of it ("calendar", "ical", "json"): long pieces, short ones
            # that look like tokens (a digit, or mixed case), and every query VALUE that is not a short word
            pieces = [u.path, u.query, u.password, *u.path.split("/")]
            values = [v for _, v in urllib.parse.parse_qsl(u.query, keep_blank_values=False)]
            forms |= {p for p in pieces if p and _token_like(p, 6)}
            forms |= {x for v in values for x in (v, urllib.parse.quote(v, safe="")) if len(v) >= 6 or _token_like(v, 4)}
    return sorted((f for f in forms if f), key=len, reverse=True)


class NotConfigured(Exception):
    """A setting the source needs is empty: no request is made and the values stay None."""

    def __init__(self, keys: list[str]):
        super().__init__(", ".join(keys))
        self.keys = keys


def _no_constant(name):
    raise ValueError(f"invalid number {name}")


def system_zone(now: dt.datetime) -> dt.tzinfo:
    """The machine's own zone with its DST rules; a fixed offset only when its name is not an IANA one."""
    return tzmod.get_zone(_local_tzname()) or now.astimezone().tzinfo or dt.timezone.utc


def expand(template: str, settings: dict, *, whole: bool = False) -> str:
    """Fill `{settings.<key>}` in a manifest template. A value is percent-encoded, except a placeholder that opens the
    template when `whole`: it is the entire address and goes in as is. Raises NotConfigured when a value is empty."""
    out, missing = [], []
    for i, part in enumerate(D.parse_template(template)):
        if isinstance(part, str):
            out.append(part)
            continue
        key = part[0][len("settings."):]
        value = settings.get(key)
        if value is None or value == "":
            missing.append(key)
            continue
        text = D.format_value(value) or ""
        out.append(text if whole and i == 0 else urllib.parse.quote(text, safe=""))
    if missing:
        raise NotConfigured(missing)
    return "".join(out)


class ExtSource(Source):
    """Base of every package source on the registry (name `ext.<id>`, paths `ext.<id>.<key>`)."""

    max_backoff = 3600.0   # failed polls back off from `interval` up to an hour (built-in sources: 15 minutes)

    def __init__(self, pkg: SourcePackage, settings: dict, *, now: Callable[[], dt.datetime] | None = None,
                 secret_keys=None):
        """`secret_keys`: the settings to hide (default: the ones the manifest flags). The manager passes more: a value once stored as
        secret stays secret, whatever a later version of the package says about the setting."""
        super().__init__()
        self.pkg, self.settings = pkg, settings
        self.name = PREFIX + pkg.id
        self.interval = float(pkg.interval)
        self.paths = tuple(f"{self.name}.{k}" for k in pkg.provides)
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))
        secrets = [settings[k] for k in (pkg.secret_keys if secret_keys is None else secret_keys)
                   if isinstance(settings.get(k), str) and settings[k]]
        self._secrets = sorted({f for s in secrets for f in secret_forms(s)}, key=len, reverse=True)

    def scrub(self, text: str) -> str:
        """`text` without any secret setting value (exact copies and the common encodings of it)."""
        for s in self._secrets:
            text = text.replace(s, REDACTED)
        return text

    def poll(self) -> dict:
        self.warning = None
        try:
            return self._poll()
        finally:
            if self.warning:   # warnings are shown in the UI too: same rule as errors
                self.warning = self.scrub(self.warning)

    def _poll(self) -> dict:
        try:
            out = self._collect()
            return self._publish(out)
        except NotConfigured as e:
            self.warning = "not configured: set " + ", ".join(e.keys)
            return {}
        except SourceError as e:
            raise SourceError(self.scrub(str(e)), e.status) from None
        except PackageError as e:   # code tier: crash, timeout, bad output, approval gone
            raise SourceError(self.scrub("; ".join(e.errors))) from None
        except Exception as e:  # noqa: BLE001 - a package source must never take the registry thread down; text is scrubbed
            raise SourceError(self.scrub(f"{type(e).__name__}: {e}")[:300]) from None

    def _collect(self) -> dict:
        raise NotImplementedError

    def _publish(self, out) -> dict:
        """Check a poll's raw output and prefix it. Raises SourceError. Keys not produced are None, so every path is present."""
        if not isinstance(out, dict):
            raise SourceError(f"poll returned {type(out).__name__}, expected an object")
        bad = [k for k in out if not (isinstance(k, str) and KEY_RE.fullmatch(k))]
        if bad:
            raise SourceError("output keys must be lowercase letters, digits and '_'")
        extra = sorted(k for k in out if k not in self.pkg.provides)
        if extra:
            raise SourceError(f"output key '{extra[0][:40]}' is not listed in provides")
        try:
            size = len(json.dumps(out, allow_nan=False))
        except (TypeError, ValueError, RecursionError):
            raise SourceError("output is not plain JSON") from None
        if size > MAX_OUTPUT_BYTES:
            raise SourceError(f"output is {size} bytes (max {MAX_OUTPUT_BYTES})")
        return {f"{self.name}.{k}": out.get(k) for k in self.pkg.provides}


class _Fetching(ExtSource):
    def __init__(self, pkg, settings, *, fetch=https_fetch, timeout: float = DEFAULT_TIMEOUT_S, now=None, secret_keys=None,
                 host_ok: Callable[[str], bool] | None = None):
        """`host_ok(host)`: the manager's last word on where saved secrets may go (they are pinned to a host); None = no pins."""
        super().__init__(pkg, settings, now=now, secret_keys=secret_keys)
        self._fetch, self._timeout, self._host_ok = fetch, timeout, host_ok

    def _get(self) -> bytes:
        url = expand(self.pkg.url, self.settings, whole=True)
        if not url.lower().startswith("https://") or len(url) > MAX_URL_CHARS or any(ord(c) <= 32 or ord(c) == 127 for c in url):
            raise SourceError("the address must be an https:// address without spaces")
        try:
            host = host_of_url(url)                    # the same reading of the host as the pin and the card: fail closed
        except HostError as e:
            raise SourceError(str(e)) from None
        if self._host_ok is not None and not self._host_ok(host):
            raise SourceError("this is not the host your saved settings were saved for: confirm it in Settings, Data sources")
        try:
            return self._fetch(with_host(url, host), self._timeout)   # and the request goes to exactly that name
        except FetchError as e:
            raise SourceError(str(e), e.status) from None


class HttpJsonSource(_Fetching):
    def __init__(self, pkg, settings, **kw):
        super().__init__(pkg, settings, **kw)
        self._paths = {k: jsonpath.parse(p) for k, p in pkg.fields.items()}   # validated at load

    def _collect(self) -> dict:
        try:
            doc = json.loads(self._get(), parse_constant=_no_constant)
        except (ValueError, RecursionError):   # JSONDecodeError, UnicodeDecodeError, NaN
            raise SourceError("malformed JSON") from None
        out = {k: jsonpath.evaluate(p, doc) for k, p in self._paths.items()}
        missing = [k for k, v in out.items() if v is None]
        if len(missing) == len(out):
            raise SourceError("the response has none of the expected fields")
        if missing:
            self.warning = "no value for: " + ", ".join(missing[:8])
        return out


class IcalSource(_Fetching):
    def _zone(self, now: dt.datetime) -> dt.tzinfo:
        name = expand(self.pkg.timezone, self.settings, whole=True) if self.pkg.timezone.startswith("{") else self.pkg.timezone   # a zone name is not an address part: no encoding
        if name:
            zone = tzmod.get_zone(name)
            if zone is not None:
                return zone
            self.warning = f"unknown time zone '{name[:40]}', using the system zone"
        return system_zone(now)

    def _collect(self) -> dict:
        try:
            tz_ = self._zone(self._now())
        except NotConfigured:   # the zone setting is optional: empty means the system zone
            tz_ = system_zone(self._now())
        text = self._get().decode("utf-8-sig", "replace")
        now = self._now()
        try:
            res = parse_ical(text, now, tz_, self.pkg.max_events)
        except IcalError as e:
            raise SourceError(str(e)) from None
        if res.warnings:
            self.warning = "; ".join(([self.warning] if self.warning else []) + res.warnings)
        ev = res.events
        return {"events": ev, "count": len(ev), "next_title": ev[0]["title"] if ev else None,
                "next_start": ev[0]["start"] if ev else None}


class CodeSource(ExtSource):
    """`poll(settings, now)` of an approved `source.py`, run in the same guarded child process as `screen.py`.

    `code_for_run()` is the store's check: it re-reads the file, compares its sha256 with the approval (a changed file
    revokes it) and returns the bytes to run, so what runs is what was approved."""

    def __init__(self, pkg, settings, *, code_for_run: Callable[[], tuple[bytes, object]], timeout: float = SOURCE_TIMEOUT_S,
                 python: str | None = None, now=None, secret_keys=None):
        super().__init__(pkg, settings, now=now, secret_keys=secret_keys)
        self._code_for_run, self._timeout, self._python = code_for_run, timeout, python

    def _collect(self) -> dict:
        code, cwd = self._code_for_run()
        return run_source(code, cwd, self.settings, self._now(), timeout=self._timeout, python=self._python)


def build_source(pkg: SourcePackage, settings: dict, *, fetch=https_fetch, now=None, secret_keys=None, host_ok=None,
                 **code_kw) -> ExtSource:
    """The registry source for an installed package. `settings` are the resolved values, secrets included."""
    if pkg.kind == "http_json":
        return HttpJsonSource(pkg, settings, fetch=fetch, now=now, secret_keys=secret_keys, host_ok=host_ok)
    if pkg.kind == "ical":
        return IcalSource(pkg, settings, fetch=fetch, now=now, secret_keys=secret_keys, host_ok=host_ok)
    return CodeSource(pkg, settings, now=now, secret_keys=secret_keys, **code_kw)
