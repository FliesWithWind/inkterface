"""The default `fetch(url, timeout) -> bytes` of data source packages: https only (redirects included), a response cap and
a deadline for the whole transfer. Raises `FetchError`, whose text never holds the URL (it may carry a secret token)."""
from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.request

from .. import tls
from ..sources.netfetch import FetchError

MAX_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT_S = 15.0


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise FetchError("redirect to a non-https address refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def https_fetch(url: str, timeout: float = DEFAULT_TIMEOUT_S) -> bytes:
    if not url.lower().startswith("https://"):
        raise FetchError("only https:// addresses are allowed")
    deadline = time.monotonic() + timeout
    chunks: list[bytes] = []
    total = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "inkterface-source/1", "Accept": "application/json, text/calendar, */*"})
        opener = urllib.request.build_opener(_HttpsOnly, urllib.request.HTTPSHandler(context=tls.make_ssl_context()))
        with opener.open(req, timeout=timeout) as r:
            length = r.headers.get("Content-Length", "")
            if length.isdigit() and int(length) > MAX_BYTES:
                raise FetchError("response too large")
            while chunk := r.read1(64 * 1024):
                total += len(chunk)
                if total > MAX_BYTES:
                    raise FetchError("response too large")
                if time.monotonic() > deadline:
                    raise FetchError(f"timed out after {timeout:g}s")
                chunks.append(chunk)
    except FetchError:
        raise
    except urllib.error.HTTPError as e:
        raise FetchError(f"HTTP {e.code}", e.code) from None
    except ValueError:   # a bad address: urllib's text quotes it
        raise FetchError("invalid address") from None
    except http.client.HTTPException as e:   # truncated or garbled reply, InvalidURL: only the class name (its text quotes the address)
        raise FetchError(type(e).__name__) from None
    except (urllib.error.URLError, OSError) as e:   # DNS, TLS, refused, socket timeout
        raise FetchError(f"{type(e).__name__}: {tls.describe(e)}") from None
    return b"".join(chunks)
