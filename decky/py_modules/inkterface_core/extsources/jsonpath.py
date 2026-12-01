"""A small, safe JSONPath subset for `http_json` data sources. Standard library only, no `eval`.

    $                 the whole document (every path starts with it)
    .name  ['name']   a member of an object
    [3]  [-1]         an element of an array (negative counts from the end)
    [*]               every element of an array (or every value of an object): the result is a LIST, and the
                      rest of the path is applied to each element (an element that does not match gives None)

Not supported, rejected when the manifest is validated: filters `[?()]`, recursive descent `..`, slices, unions,
functions. `evaluate()` never raises for any JSON value: a path that does not match gives None.
"""
from __future__ import annotations

import re
from typing import Any

MAX_PATH_CHARS = 200
MAX_SEGMENTS = 16
MAX_FANOUT = 1000      # elements one `[*]` visits (a hostile response cannot make a path expensive)
_NAME = re.compile(r"[A-Za-z0-9_-]+")
_INDEX = re.compile(r"-?\d{1,9}")
_WILD = object()


class PathError(ValueError):
    """The path expression is not in the supported subset."""


def parse(path: str) -> tuple:
    """Segments of `path`: str (member), int (index) or the wildcard marker. Raises PathError."""
    if not isinstance(path, str) or not path.startswith("$"):
        raise PathError("must start with '$'")
    if len(path) > MAX_PATH_CHARS:
        raise PathError(f"too long (max {MAX_PATH_CHARS} characters)")
    out: list = []
    i, n = 1, len(path)
    while i < n:
        c = path[i]
        if c == ".":
            m = _NAME.match(path, i + 1)
            if not m:
                raise PathError(f"expected a member name after '.' at position {i}" + (" ('..' is not supported)" if path[i + 1:i + 2] == "." else ""))
            out.append(m.group())
            i = m.end()
        elif c == "[":
            j = path.find("]", i)
            if j < 0:
                raise PathError(f"unclosed '[' at position {i}")
            inner = path[i + 1:j]
            if inner == "*":
                out.append(_WILD)
            elif _INDEX.fullmatch(inner):
                out.append(int(inner))
            elif len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in "'\"" and inner[0] not in inner[1:-1] and "\\" not in inner:
                out.append(inner[1:-1])
            else:
                raise PathError(f"unsupported subscript [{inner}] at position {i} (use [n], [*] or ['name'])")
            i = j + 1
        else:
            raise PathError(f"unexpected {c!r} at position {i}")
        if len(out) > MAX_SEGMENTS:
            raise PathError(f"too many segments (max {MAX_SEGMENTS})")
    return tuple(out)


def _walk(cur: Any, segs: tuple) -> Any:
    for k, seg in enumerate(segs):
        if seg is _WILD:
            if isinstance(cur, dict):
                items = list(cur.values())
            elif isinstance(cur, list):
                items = cur
            else:
                return []
            rest = segs[k + 1:]
            return [_walk(x, rest) for x in items[:MAX_FANOUT]]
        if isinstance(seg, int):
            if not isinstance(cur, list) or not -len(cur) <= seg < len(cur):
                return None
            cur = cur[seg]
        else:
            if not isinstance(cur, dict) or seg not in cur:
                return None
            cur = cur[seg]
    return cur


def evaluate(segments: tuple, doc: Any) -> Any:
    """The value `segments` (from parse) selects in `doc`, or None."""
    return _walk(doc, segments)
