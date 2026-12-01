"""Try a data source package without installing it, and without the network.

    python -m inkterface_core.extsources <package folder> [--body FILE] [--set KEY=VALUE]... [--now 2026-12-01T08:00:00+01:00] [--allow-code]

`--body` is what the server would answer (a JSON document for `http_json`, an .ics file for `ical`); the package's settings
come from `--set` (JSON values, or bare strings) over its defaults. Prints what the source would publish, as the registry
sees it (`ext.<id>.<key>`), plus the warning. A `code` source needs `--allow-code`: it runs in the guarded child process
(not a sandbox) without any approval step, so only use it on code you wrote or read.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from ..packages import PackageError
from ..screens import ScreenError
from ..sources import SourceError
from .manifest import load_source
from .sources import CodeSource, build_source


def _settings(items: list[str]) -> dict:
    out = {}
    for item in items:
        k, sep, raw = item.partition("=")
        if not sep:
            raise ScreenError(f"--set {item!r}: expected key=value")
        try:
            out[k] = json.loads(raw)
        except ValueError:
            out[k] = raw
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m inkterface_core.extsources", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("package", type=Path, help="data source package folder")
    ap.add_argument("--body", type=Path, help="the server's answer, from a file (http_json, ical)")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="a setting value")
    ap.add_argument("--now", help="the time to use, ISO 8601 with an offset (default: now)")
    ap.add_argument("--allow-code", action="store_true", help="run source.py (guarded child process, not a sandbox)")
    args = ap.parse_args(argv)
    try:
        pkg = load_source(args.package)
        now = dt.datetime.fromisoformat(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
        if now.tzinfo is None:
            raise ScreenError("--now needs an offset, for example 2026-12-01T08:00:00+01:00")
        values = pkg.resolve_settings(_settings(args.set))
        if pkg.kind == "code":
            if not args.allow_code:
                raise ScreenError("source.py: this source runs code; pass --allow-code to run it (guarded child process, not a sandbox)")
            src = CodeSource(pkg, values, code_for_run=lambda: (pkg.code_path.read_bytes(), pkg.root), now=lambda: now)
        else:
            if args.body is None:
                raise ScreenError(f"a {pkg.kind} source needs --body FILE (what the server would answer)")
            body = args.body.read_bytes()
            src = build_source(pkg, values, fetch=lambda url, timeout: body, now=lambda: now)
        out = src.poll()
    except (ScreenError, PackageError, SourceError, ValueError, OSError) as e:
        print("\n".join(e.errors) if isinstance(e, ScreenError) else str(e), file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2, ensure_ascii=False))
    if src.warning:
        print(f"warning: {src.warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
