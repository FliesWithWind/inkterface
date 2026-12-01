"""Property tests of the host reading: whatever is accepted is one canonical string that the request really goes to (issue #14)."""
import urllib.parse
import urllib.request

import pytest

pytest.importorskip("hypothesis")  # optional: a bare `pip install pytest` still runs the rest of the suite

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

from inkterface_core.extsources.hosts import HostError, host_of_url, normalise_host, with_host  # noqa: E402

PBT = settings(max_examples=400, derandomize=True, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
CHARS = st.sampled_from(list("abcXYZ019-._") + ["%68", "%2E", "%3A", "%40", "%2F", "%25", "%C3%BC", "\u00fc", "\uff45", ".", ":", "@", "[", "]", " ", "xn--", "%"])
HOSTS = st.lists(CHARS, max_size=10).map("".join)


@PBT
@given(HOSTS)
def test_an_accepted_host_is_canonical_and_plain(raw):
    try:
        h = normalise_host(raw)
    except HostError:
        return
    assert normalise_host(h if ":" not in h else f"[{h}]") == h                    # idempotent
    assert h == h.lower() and not any(c in h for c in "/?#@\\ %[]") and h.isascii() and not h.endswith(".") and h
    assert (":" in h) == (urllib.parse.unquote(raw).startswith("[") or raw.startswith("["))   # a colon only in an IPv6 address


@PBT
@given(HOSTS, st.sampled_from(["", ":443", ":8443"]), st.sampled_from(["", "u:p@"]), st.sampled_from(["/", "/a/b?c=d", ""]))
def test_the_request_goes_to_the_host_that_was_pinned(raw, port, userinfo, path):
    url = f"https://{userinfo}{raw}{port}{path}"
    if userinfo:
        with pytest.raises(HostError):                                             # userinfo is refused, never carried into the request
            host_of_url(url)
        return
    try:
        pinned = host_of_url(url)
    except HostError:
        return
    target = with_host(url, pinned)
    assert host_of_url(target) == pinned                                           # the rebuilt address reads the same
    connect = urllib.request.Request(target).host                                  # what urllib would connect to (no userinfo: it is refused) ...
    if ":" in pinned:
        assert connect[1:connect.index("]")] == pinned
    else:
        name = urllib.parse.unquote(connect.partition(":")[0])
        assert name.encode("idna").decode("ascii").lower().rstrip(".") == pinned    # ... is the pinned name, byte for byte


@PBT
@given(st.text(max_size=40))
def test_arbitrary_text_never_raises_anything_but_host_error(text):
    for f in (normalise_host, host_of_url):
        try:
            f(text)
        except HostError:
            pass
