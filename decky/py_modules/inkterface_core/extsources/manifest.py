"""source.json loader and validator for data source packages. Collects every problem, each prefixed with its JSON path.

A package is `<id>/source.json` plus optional `assets/`, `sample-data.json` and, for `kind: "code"` only, `source.py`.
See docs/source-packages.md. The code here only reads and checks files; it never runs `source.py`.
"""
from __future__ import annotations

import difflib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import tz as tzmod
from ..packages.extract import EXEC_SUFFIXES, PackageError, extract_zip
from ..packages.store import PackageKind
from ..screens import ScreenError
from ..screens import data as D
from ..screens.schema import (ID_RE, KEY_RE, MAX_CODE_BYTES, MAX_JSON_BYTES, SEMVER_RE, _is_int, _no_const, _no_dupes,
                              _Validator, _validate_settings, resolve_settings)
from . import jsonpath

CODE_FILE = "source.py"
KINDS = ("http_json", "ical", "code")
ICAL_PROVIDES = ("events", "count", "next_title", "next_start")
MIN_INTERVAL, MAX_INTERVAL, DEFAULT_INTERVAL = 60, 86400, 900
MAX_FIELDS = 32
MAX_URL_CHARS = 500
MAX_SAMPLE_BYTES = 64 * 1024
DEFAULT_MAX_EVENTS = 5
COMMON_KEYS = {"schema", "id", "name", "version", "author", "description", "kind", "interval", "settings"}
KIND_KEYS = {"http_json": {"url", "fields"}, "ical": {"url", "timezone", "max_events"}, "code": {"provides"}}


@dataclass
class SourcePackage:
    root: Path
    id: str
    name: str
    version: str
    author: str
    kind: str
    description: str = ""
    interval: int = DEFAULT_INTERVAL
    url: str = ""                                  # template, http_json and ical
    fields: dict = field(default_factory=dict)     # http_json: output key -> JSONPath
    timezone: str = ""                             # ical: IANA name or "{settings.key}"; "" = the system zone
    max_events: int = DEFAULT_MAX_EVENTS           # ical
    provides: tuple = ()                           # output keys (the part after `ext.<id>.`)
    settings: list[dict] = field(default_factory=list)

    @property
    def code_path(self) -> Path | None:
        return self.root / CODE_FILE if self.kind == "code" else None

    @property
    def secret_keys(self) -> list[str]:
        return [s["key"] for s in self.settings if s.get("secret")]

    def resolve_settings(self, overrides=None) -> dict:
        return resolve_settings(self.settings, overrides)

    def sample_data(self) -> dict:
        """sample-data.json (validated at load), else {}."""
        f = self.root / "sample-data.json"
        return json.loads(f.read_text("utf-8")) if f.is_file() else {}


def template_refs(v: _Validator, text: str, path: str) -> list[str] | None:
    """Setting keys a URL / timezone template reads, or None after reporting a problem. Only `{settings.<key>}`, no format spec."""
    try:
        parts = D.parse_template(text)
    except ValueError as e:
        v.err(path, f"bad template: {e}")
        return None
    keys, ok = [], True
    for p in parts:
        if isinstance(p, str):
            continue
        ref, spec = p
        kind = D.source_kind(ref, v.setting_kinds) if ref.startswith("settings.") else None
        if kind not in (D.STRING, D.NUMBER) or spec:
            v.err(path, f"'{{{ref}{':' + spec if spec else ''}}}' is not allowed: use {{settings.<key>}} of a string, enum or number setting")
            ok = False
        else:
            keys.append(ref[len("settings."):])
    return keys if ok else None


def validate_source(data: Any, root: Path | None = None, folder_name: str | None = None) -> list[str]:
    """All problems in a parsed source.json (empty list = valid). `root` enables the file checks."""
    v = _Validator(root)
    kind = data.get("kind") if isinstance(data, dict) else None
    allowed = COMMON_KEYS | KIND_KEYS.get(kind, set().union(*KIND_KEYS.values()))
    if not v.obj(data, "", allowed, {"schema", "id", "name", "version", "author", "kind"}):
        return v.errors
    if data.get("schema") != 1 and "schema" in data:
        v.err("schema", "must be 1")
    if "id" in data and v.string(data["id"], "id", 64, ID_RE, "id (lowercase a-z, 0-9, '-')"):
        if folder_name is not None and data["id"] != folder_name:
            v.err("id", f"'{data['id']}' must match the folder name '{folder_name}'")
    for k, n in (("name", 80), ("author", 80), ("description", 500)):
        if k in data:
            v.string(data[k], k, n)
    if "version" in data:
        v.string(data["version"], "version", 40, SEMVER_RE, "version (expected x.y.z)")
    if "kind" in data and kind not in KINDS:
        v.err("kind", f"must be one of {list(KINDS)}")
        kind = None
    if "interval" in data and not (_is_int(data["interval"]) and MIN_INTERVAL <= data["interval"] <= MAX_INTERVAL):
        v.err("interval", f"must be an integer from {MIN_INTERVAL} to {MAX_INTERVAL} seconds")
    if "settings" in data:
        _validate_settings(v, data["settings"], allow_secret=True)
    if kind in ("http_json", "ical"):
        _validate_url(v, data)
    if kind == "http_json":
        _validate_fields(v, data)
    elif kind == "ical":
        _validate_ical(v, data)
    elif kind == "code":
        _validate_provides(v, data)
    if root is not None and kind is not None:
        _validate_files(v, root, kind)
    return v.errors


def _validate_url(v: _Validator, data: dict) -> None:
    if "url" not in data:
        return v.err("url", "required")
    if not v.string(data["url"], "url", MAX_URL_CHARS):
        return
    url = data["url"]
    if template_refs(v, url, "url") is None:
        return
    if not url.startswith("{") and not url.lower().startswith("https://"):
        v.err("url", "must start with https:// (or with a {settings.<key>} that holds the whole address)")


def _validate_fields(v: _Validator, data: dict) -> None:
    f = data.get("fields")
    if f is None:
        return v.err("fields", "required")
    if not isinstance(f, dict) or not f:
        return v.err("fields", "must be an object with at least one entry: output key -> JSONPath")
    if len(f) > MAX_FIELDS:
        v.err("fields", f"too many ({len(f)} > {MAX_FIELDS})")
    for key, path in list(f.items())[:MAX_FIELDS]:
        if not KEY_RE.fullmatch(key) or len(key) > 40:
            v.err(f"fields.{key}", "output key must be lowercase letters, digits and '_', starting with a letter")
        try:
            jsonpath.parse(path)
        except jsonpath.PathError as e:
            v.err(f"fields.{key}", f"bad path: {e}")


def _validate_ical(v: _Validator, data: dict) -> None:
    tzv = data.get("timezone")
    if tzv is not None and v.string(tzv, "timezone", 80):
        if tzv.startswith("{"):
            refs = template_refs(v, tzv, "timezone")
            if refs is not None and not (len(refs) == 1 and tzv == "{settings." + refs[0] + "}"):
                v.err("timezone", "a template must be exactly one {settings.<key>}")
        elif tzmod.get_zone(tzv) is None:
            v.err("timezone", f"unknown time zone '{tzv}'")
    if "max_events" in data and not (_is_int(data["max_events"]) and 1 <= data["max_events"] <= 20):
        v.err("max_events", "must be an integer from 1 to 20")


def _validate_provides(v: _Validator, data: dict) -> None:
    p = data.get("provides")
    if p is None:
        return v.err("provides", "required for code sources: the output keys poll() returns")
    if not (isinstance(p, list) and 1 <= len(p) <= MAX_FIELDS and all(isinstance(k, str) and KEY_RE.fullmatch(k) and len(k) <= 40 for k in p)
            and len(set(p)) == len(p)):
        v.err("provides", f"must be 1 to {MAX_FIELDS} unique output keys (lowercase letters, digits, '_')")


def _validate_files(v: _Validator, root: Path, kind: str) -> None:
    code = root / CODE_FILE
    if kind == "code":
        if not code.is_file():
            v.err("kind", f"'code' needs a {CODE_FILE} next to source.json")
        elif code.stat().st_size > MAX_CODE_BYTES:
            v.err("kind", f"{CODE_FILE} too large (max {MAX_CODE_BYTES} bytes)")
    elif code.exists():
        v.err("kind", f"{CODE_FILE} is only used by kind 'code'")
    if (root / "screen.json").exists():
        v.err("", "a package is either a screen (screen.json) or a source (source.json), not both")
    sample = root / "sample-data.json"
    if sample.is_file():
        if sample.stat().st_size > MAX_SAMPLE_BYTES:
            return v.err("sample-data.json", f"too large (max {MAX_SAMPLE_BYTES} bytes)")
        try:
            doc = json.loads(sample.read_text("utf-8"), object_pairs_hook=_no_dupes, parse_constant=_no_const)
        except (ValueError, UnicodeDecodeError) as e:
            return v.err("sample-data.json", f"invalid JSON: {e}")
        if not isinstance(doc, dict) or not all(KEY_RE.fullmatch(k) for k in doc):
            v.err("sample-data.json", "must be an object whose keys are output keys (lowercase letters, digits, '_')")


def load_source(path: str | Path, folder_name: str | None = None) -> SourcePackage:
    """Load and fully validate a source package folder. Raises ScreenError listing every problem."""
    root = Path(path)
    f = root / "source.json"
    if not f.is_file():
        raise ScreenError(f"{f}: not found (a source package is a folder containing source.json)")
    if f.stat().st_size > MAX_JSON_BYTES:
        raise ScreenError(f"{f}: too large (max {MAX_JSON_BYTES} bytes)")
    try:
        data = json.loads(f.read_text("utf-8"), object_pairs_hook=_no_dupes, parse_constant=_no_const)
    except (ValueError, UnicodeDecodeError) as e:
        raise ScreenError(f"source.json: invalid JSON: {e}") from None
    errs = validate_source(data, root, folder_name or root.resolve().name)
    if errs:
        raise ScreenError([f"source.json: {e}" for e in errs])
    kind = data["kind"]
    fields = dict(data.get("fields", {}))
    provides = {"http_json": tuple(fields), "ical": ICAL_PROVIDES}.get(kind) or tuple(data.get("provides", ()))
    return SourcePackage(root=root, id=data["id"], name=data["name"], version=data["version"], author=data["author"],
                         kind=kind, description=data.get("description", ""), interval=data.get("interval", DEFAULT_INTERVAL),
                         url=data.get("url", ""), fields=fields, timezone=data.get("timezone", ""),
                         max_events=data.get("max_events", DEFAULT_MAX_EVENTS), provides=provides,
                         settings=data.get("settings", []))


def check_source_package(pkg: SourcePackage) -> None:
    """Rules on top of `load_source` for shareable packages: the code tier is one `source.py`, nothing else runs."""
    errs = [f"{p.relative_to(pkg.root).as_posix()}: executable file types are not allowed (only {CODE_FILE})"
            for p in sorted(pkg.root.rglob("*"))
            if p.is_file() and p.name != CODE_FILE and p.suffix.lower() in EXEC_SUFFIXES]
    if errs:
        raise PackageError(errs)


def load_source_zip(src: Path | bytes, workdir: Path) -> SourcePackage:
    """Extract into `workdir` (same hardened importer as screens) and validate. Raises PackageError."""
    top = extract_zip(src, workdir)
    try:
        pkg = load_source(workdir / top)
    except ScreenError as e:
        raise PackageError(e.errors) from None
    check_source_package(pkg)
    return pkg


SOURCE = PackageKind("source", CODE_FILE, load_source, load_source_zip)
