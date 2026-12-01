"""https_fetch: https only (redirects too), size cap, deadline, and error texts that never hold the address."""
import http.client
import urllib.error
import urllib.request

import pytest

from inkterface_core.extsources import fetch as F
from inkterface_core.sources.netfetch import FetchError

URL = "https://cal.example/private/token-abc123"


class FakeResp:
    def __init__(self, chunks, length=None):
        self.chunks, self.headers = list(chunks), ({"Content-Length": str(length)} if length is not None else {})

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read1(self, n):
        return self.chunks.pop(0) if self.chunks else b""


def patch_opener(monkeypatch, result):
    class Opener:
        def open(self, req, timeout=None):
            if isinstance(result, BaseException):
                raise result
            return result

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: Opener())


def test_good_answer_is_joined(monkeypatch):
    patch_opener(monkeypatch, FakeResp([b"ab", b"cd"], length=4))
    assert F.https_fetch(URL, 5) == b"abcd"


@pytest.mark.parametrize("url", ["http://x.example/", "ftp://x", "file:///etc/passwd", "x.example", "", "HTTP://X"])
def test_only_https_addresses_are_fetched(url, monkeypatch):
    patch_opener(monkeypatch, AssertionError("must not connect"))
    with pytest.raises(FetchError, match="only https"):
        F.https_fetch(url)


def test_uppercase_scheme_is_https_too(monkeypatch):
    patch_opener(monkeypatch, FakeResp([b"x"]))
    assert F.https_fetch("HTTPS://X.example/") == b"x"


def test_redirects_to_http_are_refused_and_https_ones_followed():
    h = F._HttpsOnly()
    req = urllib.request.Request(URL)
    with pytest.raises(FetchError, match="non-https") as e:
        h.redirect_request(req, None, 302, "Found", {}, "http://evil.example/")
    assert "token-abc123" not in str(e.value)
    assert h.redirect_request(req, None, 302, "Found", {}, "https://ok.example/").full_url == "https://ok.example/"


def test_response_cap_by_header_and_by_stream(monkeypatch):
    patch_opener(monkeypatch, FakeResp([b"x"], length=F.MAX_BYTES + 1))
    with pytest.raises(FetchError, match="too large"):
        F.https_fetch(URL)
    patch_opener(monkeypatch, FakeResp([b"x" * 1024 * 1024] * 3))
    with pytest.raises(FetchError, match="too large"):
        F.https_fetch(URL)


def test_deadline_covers_the_whole_transfer(monkeypatch):
    t = iter([0.0, 0.0, 99.0, 99.0])
    monkeypatch.setattr(F.time, "monotonic", lambda: next(t))
    patch_opener(monkeypatch, FakeResp([b"x", b"y"]))
    with pytest.raises(FetchError, match="timed out"):
        F.https_fetch(URL, 5)


@pytest.mark.parametrize("exc, want", [
    (urllib.error.HTTPError(URL, 404, "Not Found", {}, None), "HTTP 404"),
    (urllib.error.URLError(OSError("Name or service not known")), "Name or service not known"),
    (TimeoutError("timed out"), "TimeoutError"),
    (http.client.InvalidURL(f"URL can't contain control characters. {URL!r}"), "InvalidURL"),
    (ValueError(f"unknown url type: {URL!r}"), "invalid address"),
    (http.client.IncompleteRead(b"x"), "IncompleteRead")])
def test_error_texts_never_contain_the_address(monkeypatch, exc, want):
    patch_opener(monkeypatch, exc)
    with pytest.raises(FetchError) as e:
        F.https_fetch(URL)
    assert want in str(e.value) and "token-abc123" not in str(e.value) and "cal.example" not in str(e.value)
    if isinstance(exc, urllib.error.HTTPError):
        assert e.value.status == 404
