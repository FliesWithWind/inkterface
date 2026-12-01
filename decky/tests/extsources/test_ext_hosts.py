"""Issue #14: one reading of the host for the pin, the card and the request."""
import json

import pytest
from extlib import NOW, FakeFetch, source_doc, source_zip
from test_ext_manager import Env  # noqa: F401

from inkterface_core.extsources import build_source, load_source
from inkterface_core.extsources.hosts import HostError, host_of_url, normalise_host, with_host
from inkterface_core.sources import SourceError

KEY = "KEY-123-abcdef"


# ---- normalise_host: every spelling of the same host gives one string ------------------------------------------------------------
@pytest.mark.parametrize("raw, want", [
    ("example.com", "example.com"), ("EXAMPLE.Com", "example.com"), ("Example.COM.", "example.com"),
    ("local%68ost", "localhost"), ("LOCAL%68OST", "localhost"), ("%6cocalhost", "localhost"), ("local%68ost.", "localhost"),
    ("api%2Eexample%2Ecom", "api.example.com"),                                   # an encoded dot
    ("b\u00fccher.example", "xn--bcher-kva.example"), ("B\u00dcCHER.example", "xn--bcher-kva.example"), ("b%C3%BCcher.example", "xn--bcher-kva.example"),
    ("xn--bcher-kva.example", "xn--bcher-kva.example"), ("XN--BCHER-KVA.example", "xn--bcher-kva.example"),
    ("\uff45xample\uff0ecom", "example.com"),                                       # full-width letters and dot
    ("[::1]", "::1"), ("[0:0:0:0:0:0:0:1]", "::1"), ("[2001:DB8::0001]", "2001:db8::1"), ("[%3A%3A1]", "::1"),
    ("127.0.0.1", "127.0.0.1"), ("a_b.example", "a_b.example"), ("a-b.example", "a-b.example"),
])
def test_every_spelling_of_a_host_is_one_string(raw, want):
    assert normalise_host(raw) == want


@pytest.mark.parametrize("raw", [
    "", ".", "..", "a..b", ".a", "a b", "a\tb", "a\nb", "a/b", "a?b", "a#b", "a@b", "a\\b", "a:80", "a%3A80", "a%2Fb", "a%40b", "a%25b", "a%0Ab",
    "a%00b", "a%ZZ", "a%FF", "%", "[::1", "::1]", "[::1%25eth0]", "[fe80::1%eth0]", "[not-an-ip]", "[1.2.3.4]",
    "xn--", "xn--a-.example", "a" * 64 + ".example", "-" * 2 + ".example" * 0 + "\u0640", "a" * 254,
    "0x7f.1", "2130706433", "127.1", "0177.0.0.1", "1.2.3", "0x7f000001", "\uff11\uff12\uff17.0.0.1.1",
])
def test_a_host_that_does_not_normalise_is_refused(raw):
    with pytest.raises(HostError):
        normalise_host(raw)


def test_non_text_is_refused():
    for bad in (None, 5, b"x"):
        with pytest.raises(HostError):
            normalise_host(bad)


def test_a_host_made_only_of_digits_and_dots_must_be_a_canonical_address():
    assert normalise_host("10.0.0.1") == "10.0.0.1"
    for bad in ("10.0.1", "010.0.0.1", "10.0.0.256"):
        with pytest.raises(HostError):
            normalise_host(bad)
    assert normalise_host("10.0.0.1.example") == "10.0.0.1.example"          # a name, not an address


# ---- host_of_url / with_host ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("url, want", [
    ("https://example.com/x", "example.com"), ("HTTPS://Example.COM:8443/x?y=1#z", "example.com"),
    ("https://local%68ost:8443/x", "localhost"), ("https://[::1]:8443/x", "::1"),
    ("https://[2001:DB8::1]/", "2001:db8::1"), ("https://example.com.:443/", "example.com"), ("https://b\u00fccher.example/", "xn--bcher-kva.example"),
    ("https://example.com", "example.com"), ("https://example.com/a@b", "example.com"), ("https://example.com/?u=a@b", "example.com"),
])
def test_the_host_of_an_address(url, want):
    assert host_of_url(url) == want


@pytest.mark.parametrize("url", [
    "http://example.com/", "ftp://example.com/", "example.com/x", "https:///x", "https://", "https://:443/x", "https://example.com:/x",
    "https://example.com:99999x/x", "https://example.com:abc/", "https://[::1/x", "https://[::1]x/", "https://local%2f.example/", "https://a%3Ab.example/",
    "https://[fe80::1%25eth0]/", "https://0x7f.1/", "https://2130706433/", "https://a b.example/", "https://exa\u0000mple.com/",
])
def test_an_address_without_a_usable_host_is_refused(url):
    with pytest.raises(HostError):
        host_of_url(url)


def test_the_request_goes_to_the_normalised_host_and_nothing_else_changes():
    assert with_host("https://local%68ost:8443/a/b?c=%68#f", "localhost") == "https://localhost:8443/a/b?c=%68#f"
    assert with_host("https://[::1]:99/x", "::1") == "https://[::1]:99/x"
    assert with_host("https://b\u00fccher.example/x", "xn--bcher-kva.example") == "https://xn--bcher-kva.example/x"


@pytest.mark.parametrize("url", [
    "https://user@example.com/", "https://user:pw@example.com/", "https://a@b/", "https://a@b@example.com/", "https://a\\@b/", "https://a\\@example.com/",
    "https://@example.com/", "https://:@example.com/", "https://example.com@evil.example/", "https://good.example\\@evil.example/",
    "https://user:p%40ss@example.com:99/x", "https://u@[::1]:8443/", "https://user@local%68ost/", "https://%75ser@example.com/",
])
def test_an_address_with_userinfo_is_refused_in_every_form(url):
    """Review of #15: with_host kept the userinfo, so the connection host was 'user@host' and not the pinned name."""
    with pytest.raises(HostError, match="user name or password"):
        host_of_url(url)
    with pytest.raises(HostError):
        with_host(url, "example.com")


@pytest.mark.parametrize("url", ["https://example.com/a@b", "https://example.com/?u=a@b", "https://example.com/#a@b", "https://example.com:443/@"])
def test_an_at_sign_after_the_host_is_not_userinfo(url):
    assert host_of_url(url) == "example.com"
    assert with_host(url, "example.com") == url.replace(":443", ":443")


def test_the_message_never_contains_the_address():
    with pytest.raises(HostError) as e:
        host_of_url("https://secret-token-9f8e7d%2Fx.example/")
    assert "secret-token" not in str(e.value)


# ---- one value for the pin, the card and the request -------------------------------------------------------------------------------
@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def api(env, version, url, *, host_setting=False):
    s = [{"key": "api_key", "type": "string", "default": "", "secret": True}]
    if host_setting:
        s.append({"key": "host", "type": "string", "default": ""})
    p = env.tmp / f"h-{version}.zip"
    p.write_bytes(source_zip("api-src", doc=source_doc("api-src", "http_json", version=version, url=url, fields={"t": "$.t"}, settings=s)))
    return env.m.install(p)


@pytest.mark.parametrize("written", ["local%68ost:8443", "LOCALHOST.:8443", "[::1]:8443", "b\u00fccher.example:8443", "B%C3%9CCHER.example"])
def test_the_pin_the_card_and_the_request_agree_for_every_spelling(env, written):
    env.fetch.replies = ['{"t": 1}']
    api(env, "1.0.0", f"https://{written}/v1?k={{settings.api_key}}")
    env.m.set_settings("api-src", {"api_key": KEY})
    want = host_of_url(f"https://{written}/")
    assert env.m._pins["api-src"] == {"api_key": want}                           # the pin
    env.snap()
    assert env.fetch.urls and all(host_of_url(u) == want and f"[{want}]" in u or f"//{want}" in u for u in env.fetch.urls)   # the request
    v = api(env, "1.0.1", f"https://{written}/v2?k={{settings.api_key}}")
    assert v["confirm"]["sends_to"] == want                                       # the card
    assert KEY not in json.dumps(v)


def test_the_encoded_host_of_the_review_is_pinned_shown_and_fetched_as_localhost(env):
    env.fetch.replies = ['{"t": 1}']
    api(env, "1.0.0", "https://local%68ost:8443/x?k={settings.api_key}")
    env.m.set_settings("api-src", {"api_key": KEY})
    assert env.m._pins["api-src"] == {"api_key": "localhost"}                     # was the raw 'local%68ost'
    env.snap()
    assert set(env.fetch.urls) == {f"https://localhost:8443/x?k={KEY}"}
    v = api(env, "1.0.1", "https://localhost:9999/y?k={settings.api_key}")        # the same host spelled plainly is the same host
    assert v["confirm"]["sends_to"] == "localhost"                                # (an upgrade is still confirmed, but the pin matches)
    env.m.confirm("api-src", "1.0.1")
    assert env.m._pins["api-src"] == {"api_key": "localhost"}


def test_the_same_host_in_another_spelling_is_not_a_new_host(env):
    env.fetch.replies = ['{"t": 1}']
    api(env, "1.0.0", "https://api.good.example/v1?k={settings.api_key}")
    env.m.set_settings("api-src", {"api_key": KEY})
    pkg = load_source(env.m.store.get("api-src").path, "api-src")
    src = env.m._objects["api-src"]
    assert src._host_ok("api.good.example") and not src._host_ok("api.evil.example")
    for spelling in ("API.GOOD.EXAMPLE.", "api%2Egood.example", "api.good.example"):
        assert host_of_url(f"https://{spelling}/") == "api.good.example"
    assert pkg.id == "api-src"


def test_a_host_that_does_not_normalise_never_gets_a_request_or_a_pin(env):
    env.fetch.replies = ['{"t": 1}']
    api(env, "1.0.0", "https://{settings.host}/v1?k={settings.api_key}", host_setting=True)
    from inkterface_core.packages import PackageError
    env.m.set_settings("api-src", {"host": "good.example"})
    env.m.set_settings("api-src", {"api_key": KEY})
    env.snap()
    env.fetch.urls.clear()
    for bad in ("evil.example%2F.good.example", "a%3A99.example", "0x7f.1", "x y", "..", "[::1]"):
        with pytest.raises(PackageError, match="settings:"):
            env.m.set_settings("api-src", {"host": bad, "api_key": KEY})
        assert env.m._values["api-src"]["host"] == "good.example"                 # rolled back
    env.snap()
    assert set(env.fetch.urls) == {f"https://good.example/v1?k={KEY}"}            # unchanged, and nothing else was ever requested


def test_the_request_is_refused_before_any_fetch_when_the_pin_does_not_match(tmp_path):
    pkg = load_source(__import__("extlib").source_folder(tmp_path, kind="http_json", url="https://{settings.host}/p?k={settings.key}", fields={"t": "$.t"},
                                                         settings=[{"key": "host", "type": "string", "default": "a.example"},
                                                                   {"key": "key", "type": "string", "default": "", "secret": True}]))
    f = FakeFetch('{"t": 1}')
    src = build_source(pkg, pkg.resolve_settings({"key": KEY}), fetch=f, now=lambda: NOW, host_ok=lambda h: h == "b.example")
    with pytest.raises(SourceError, match="not the host your saved settings were saved for"):
        src.poll()
    assert f.urls == []
    src = build_source(pkg, pkg.resolve_settings({"key": KEY, "host": "B.example."}), fetch=f, now=lambda: NOW, host_ok=lambda h: h == "b.example")
    src.poll()
    assert f.urls == [f"https://b.example/p?k={KEY}"]                             # the host that was checked is the host that was called


def test_the_fetch_refuses_a_host_that_does_not_normalise(tmp_path):
    over = {"url": "{settings.addr}", "settings": [{"key": "addr", "type": "string", "default": ""}]}
    pkg = load_source(__import__("extlib").source_folder(tmp_path, kind="http_json", **{**over, "fields": {"t": "$.t"}}))
    f = FakeFetch("{}")
    for bad in ("https://a%3A80.example/", "https://0x7f.1/", "https://[::1/", "https://example.com:9x/"):
        src = build_source(pkg, pkg.resolve_settings({"addr": bad}), fetch=f, now=lambda: NOW)
        with pytest.raises(SourceError) as e:
            src.poll()
        assert "a%3A80" not in str(e.value) and f.urls == []
