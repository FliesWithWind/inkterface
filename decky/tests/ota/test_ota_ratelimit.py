"""GitHub API rate limit handling: conditional requests + on-disk cache, Retry-After, and the paths that avoid the API.

Signature gating must be identical on every path: each fallback below also has a tamper / wrong-key case.
"""
import io
import json

import pytest
from ota_helpers import OTHER_SEED, PUB, FakeGitHub, dl_url, make_image, manifest_doc, sign_doc

from inkterface_core.ota import errors as E
from inkterface_core.ota import github as G

IMG = make_image(30_000)
LIST_URL = f"{G.API}/repos/{G.REPO}/releases?per_page=20"
LATEST = f"https://github.com/{G.REPO}/releases/latest/download/"
LIMITED = G.Response(403, b"", {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1893456000"})


def find(gh, cache=None, **kw):
    return G.find_release(gh, PUB, plugin_version="1.0.0", installed_fw="1.0.0", cache=cache, **kw)


@pytest.fixture
def gh():
    return FakeGitHub()


@pytest.fixture
def cache(tmp_path):
    return G.ReleaseCache(tmp_path / "cache" / "fw-releases.json")


def sent(gh):
    """Request headers of each listing request, in order."""
    return [h for (u, _), h in zip(gh.calls, gh.sent) if u == LIST_URL]


def cache_doc(cache):
    return json.loads(cache.path.read_text())


# --- conditional requests ---------------------------------------------------------------
def test_asks_for_20_not_50(gh):
    gh.listing([gh.publish("1.2.0", IMG)])
    find(gh)
    assert gh.calls[0][0].endswith("releases?per_page=20")


def test_etag_is_stored_then_sent_and_304_uses_the_cached_list(gh, cache):
    gh.listing([gh.publish("1.2.0", IMG)], etag='"abc"', last_modified="Wed, 21 Oct 2026 07:28:00 GMT")
    assert find(gh, cache).tag == "fw-v1.2.0"
    assert sent(gh) == [{}]   # nothing cached yet: unconditional
    d = cache_doc(cache)
    assert d["etag"] == '"abc"' and d["last_modified"] == "Wed, 21 Oct 2026 07:28:00 GMT" and d["url"] == LIST_URL

    r = find(gh, cache)       # a fresh cache object (plugin restart) reads the file
    assert sent(gh)[1] == {"If-None-Match": '"abc"', "If-Modified-Since": "Wed, 21 Oct 2026 07:28:00 GMT"}
    assert r.tag == "fw-v1.2.0" and r.manifest.version == "1.2.0"   # list came from the cache (the fake answered 304 without a body)
    assert cache.limited is None


def fresh(gh, cache, now, fresh_s=100.0):
    return G.find_release(gh, PUB, plugin_version="1.0.0", installed_fw="1.0.0", cache=cache, fresh_s=fresh_s, now=now)


def test_a_fresh_cache_makes_no_listing_request_and_304_renews_it(gh, cache):
    gh.listing([gh.publish("1.2.0", IMG)], etag='"a"')
    fresh(gh, cache, 1000.0)                                 # nothing cached: asks
    assert len(sent(gh)) == 1 and cache_doc(cache)["checked_at"] == 1000.0
    assert fresh(gh, cache, 1099.0).tag == "fw-v1.2.0"       # 99 s old: no request
    assert len(sent(gh)) == 1 and cache.checked_at == 1000.0
    fresh(gh, cache, 1100.0)                                 # 100 s old: asks, 304
    assert sent(gh)[1] == {"If-None-Match": '"a"'} and cache.checked_at == 1100.0
    assert cache_doc(cache)["checked_at"] == 1100.0 and cache_doc(cache)["releases"][0]["tag_name"] == "fw-v1.2.0"


def test_a_clock_that_went_backwards_or_an_old_cache_file_is_not_fresh(gh, cache):
    gh.listing([gh.publish("1.2.0", IMG)], etag='"a"')
    fresh(gh, cache, 1000.0)
    fresh(gh, cache, 900.0)                                  # now < checked_at
    assert len(sent(gh)) == 2
    d = cache_doc(cache)
    for bad in (None, True, "1000", -5):                     # file from before checked_at existed, or damaged
        cache.path.write_text(json.dumps({**d, "checked_at": bad}))
        n = len(sent(gh))
        fresh(gh, G.ReleaseCache(cache.path), 1000.0)
        assert len(sent(gh)) == n + 1


def test_200_after_a_change_replaces_the_cache(gh, cache):
    gh.listing([gh.publish("1.2.0", IMG)], etag='"a"')
    find(gh, cache)
    gh.listing([gh.publish("1.3.0", make_image(9000, 5))], etag='"b"')
    assert find(gh, cache).tag == "fw-v1.3.0"
    assert cache_doc(cache)["etag"] == '"b"' and cache_doc(cache)["releases"][0]["tag_name"] == "fw-v1.3.0"


def test_no_validators_means_nothing_cached(gh, cache):
    gh.listing([gh.publish("1.2.0", IMG)])
    find(gh, cache)
    assert not cache.path.exists()


def test_304_to_an_unconditional_request_is_an_error(gh, cache):
    gh.routes[LIST_URL] = G.Response(304)
    with pytest.raises(E.BadResponse, match="not modified"):
        find(gh, cache)


def test_cache_is_bounded_and_keeps_only_firmware_releases(gh, cache):
    junk = [{"tag_name": f"plugin-v1.0.{i}", "body": "x" * 5000, "assets": []} for i in range(40)]
    fat = gh.publish("1.2.0", IMG)
    fat["body"] = "y" * 100_000
    fat["assets"][0]["uploader"] = {"blob": "z" * 50_000}
    gh.listing(junk + [fat], etag='"a"')
    find(gh, cache)
    assert cache.path.stat().st_size < 4096
    rels = cache_doc(cache)["releases"]
    assert [r["tag_name"] for r in rels] == ["fw-v1.2.0"]
    assert set(rels[0]["assets"][0]) == {"name", "browser_download_url", "size"}


def test_corrupt_cache_is_ignored_and_replaced(gh, cache):
    gh.listing([gh.publish("1.2.0", IMG)], etag='"good"')
    find(gh, cache)
    good = cache.path.read_text()
    d = json.loads(good)
    bad = [
        b"", b"not json", b"\xff\xfe\x00", b"[]", b'"x"', b"null",
        json.dumps({**d, "v": 2}).encode(),
        json.dumps({**d, "url": "https://api.github.com/repos/other/repo/releases?per_page=20"}).encode(),
        json.dumps({**d, "etag": 5}).encode(),
        json.dumps({**d, "etag": '"a"\r\nX-Evil: 1'}).encode(),   # would be a header injection
        json.dumps({**d, "etag": None, "last_modified": None}).encode(),
        json.dumps({**d, "releases": "nope"}).encode(),
        json.dumps({**d, "releases": [1, 2]}).encode(),
        json.dumps({**d, "releases": [{"tag_name": 7}]}).encode(),
        json.dumps({**d, "releases": [d["releases"][0]] * 51}).encode(),
        b" " * (G.MAX_CACHE + 1),
    ]
    for raw in bad:
        cache.path.write_bytes(raw)
        gh.calls.clear(), gh.sent.clear()
        assert find(gh, G.ReleaseCache(cache.path)).tag == "fw-v1.2.0"
        assert sent(gh) == [{}], raw[:40]                                 # no validator taken from a bad cache
        assert json.loads(cache.path.read_text())["etag"] == '"good"'     # and the 200 rewrote it


def test_unwritable_cache_does_not_break_the_check(gh, tmp_path):
    (tmp_path / "file").write_text("x")
    gh.listing([gh.publish("1.2.0", IMG)], etag='"a"')
    assert find(gh, G.ReleaseCache(tmp_path / "file" / "sub" / "c.json")).tag == "fw-v1.2.0"


def test_memory_only_cache(gh):
    c = G.ReleaseCache()
    gh.listing([gh.publish("1.2.0", IMG)], etag='"a"')
    find(gh, c)
    assert find(gh, c).tag == "fw-v1.2.0" and sent(gh)[1] == {"If-None-Match": '"a"'}


def test_urllib_fetch_sends_extra_headers(monkeypatch):
    seen = {}

    class R(io.BytesIO):
        status, headers = 304, {"ETag": '"a"'}

    monkeypatch.setattr(G.urllib.request, "urlopen", lambda req, timeout, context: seen.update(req=req) or R(b""))
    r = G.urllib_fetch("https://api.github.com/x", 100, {"If-None-Match": '"a"'})
    assert r.status == 304 and seen["req"].get_header("If-none-match") == '"a"'
    assert seen["req"].get_header("User-agent") == G.USER_AGENT


# --- rate limited: cache stands in ------------------------------------------------------------
def test_rate_limited_with_a_cache_uses_it_and_reports_the_limit(gh, cache):
    gh.listing([gh.publish("1.2.0", IMG)], etag='"a"')
    find(gh, cache)
    gh.routes[LIST_URL] = LIMITED
    r = find(gh, cache)
    assert r.tag == "fw-v1.2.0"
    assert isinstance(cache.limited, E.RateLimited) and cache.limited.retry_at == 1893456000.0
    assert sent(gh)[1] == {"If-None-Match": '"a"'}   # tried conditionally first
    gh.listing([gh.publish("1.2.0", IMG)], etag='"a"')
    find(gh, cache)
    assert cache.limited is None   # reset on the next call


def test_cached_path_still_verifies_the_signature(gh, cache):
    gh.listing([gh.publish("1.2.0", IMG)], etag='"a"')
    find(gh, cache)
    gh.routes[LIST_URL] = LIMITED
    good = gh.routes[dl_url("fw-v1.2.0", "manifest.json")]
    gh.routes[dl_url("fw-v1.2.0", "manifest.json")] = good.replace(b"Faster", b"Slower")   # tampered
    with pytest.raises(E.BadSignature):
        find(gh, cache)
    gh.routes[dl_url("fw-v1.2.0", "manifest.json")] = good
    with pytest.raises(E.NoTrustKey):
        G.find_release(gh, None, plugin_version="1.0.0", installed_fw="1.0.0", cache=cache)
    with pytest.raises(E.BadSignature):   # another key's signature
        raw, sig = sign_doc(manifest_doc(IMG, "1.2.0"), OTHER_SEED)
        gh.routes[dl_url("fw-v1.2.0", "manifest.json")], gh.routes[dl_url("fw-v1.2.0", "manifest.sig")] = raw, sig
        find(gh, cache)


# --- rate limited, no cache: github.com download URLs ------------------------------------------
def latest_routes(gh, version="1.2.0", seed=None):
    gh.publish(version, IMG, **({"seed": seed} if seed else {}))
    for n in ("manifest.json", "manifest.sig"):
        gh.routes[LATEST + n] = gh.routes[dl_url(f"fw-v{version}", n)]
    gh.routes[LIST_URL] = LIMITED


def test_no_cache_stable_plugin_falls_back_to_latest_download(gh, cache):
    latest_routes(gh)
    r = find(gh, cache)
    assert r.tag == "fw-v1.2.0" and r.manifest.version == "1.2.0"
    assert r.bin_url == dl_url("fw-v1.2.0", "inkterface-ee05-1.2.0.bin")
    assert r.page_url == f"https://github.com/{G.REPO}/releases/tag/fw-v1.2.0"
    assert cache.limited is not None
    assert G.download_image(gh, r) == IMG   # the install path is unchanged


def test_no_cache_without_a_cache_object_also_falls_back(gh):
    latest_routes(gh)
    assert find(gh).tag == "fw-v1.2.0"


def test_latest_download_is_signature_gated(gh, cache):
    latest_routes(gh, seed=OTHER_SEED)
    with pytest.raises(E.BadSignature):
        find(gh, cache)
    latest_routes(gh)
    gh.routes[LATEST + "manifest.json"] = gh.routes[LATEST + "manifest.json"].replace(b"Faster", b"Slower")
    with pytest.raises(E.BadSignature):
        find(gh, cache)
    latest_routes(gh)
    with pytest.raises(E.NoTrustKey):
        G.find_release(gh, None, plugin_version="1.0.0", installed_fw="1.0.0")


def test_latest_download_keeps_the_policy_checks(gh):
    latest_routes(gh)
    assert G.find_release(gh, PUB, plugin_version="1.0.0", installed_fw="1.2.0") is None      # up to date
    with pytest.raises(E.Downgrade):
        G.find_release(gh, PUB, plugin_version="1.0.0", installed_fw="2.0.0")
    latest_routes(gh, "1.4.0")
    gh.routes[LATEST + "manifest.json"], gh.routes[LATEST + "manifest.sig"] = sign_doc(
        manifest_doc(IMG, "1.4.0", min_plugin_version="9.0.0"))
    with pytest.raises(E.PluginTooOld):
        find(gh)


# --- rate limited, no cache: the releases.atom feed (works for pre-release plugins) ----------------
FEED = f"https://github.com/{G.REPO}/releases.atom"
PRE = "1.0.0-beta.2"
PRE_IMG = make_image(9_000, 7)


def entry(tag, repo=G.REPO, scheme="https"):
    return (f'<entry><id>tag:github.com,2008:Repository/1/{tag}</id>'
            f'<link rel="alternate" type="text/html" href="{scheme}://github.com/{repo}/releases/tag/{tag}"/>'
            f'<title>{tag}</title><content type="html">&lt;a href=&quot;https://github.com/{repo}/releases/tag/fw-v9.9.9&quot;&gt;'
            f'&lt;link href=&quot;https://github.com/{repo}/releases/tag/fw-v9.9.9&quot;/&gt;</content></entry>')


def feed(gh, *tags, raw=None):
    gh.routes[FEED] = raw if raw is not None else ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
                                                   + "".join(entry(t) for t in tags) + "</feed>").encode()
    gh.routes[LIST_URL] = LIMITED


def pre_find(gh, cache=None, **kw):
    kw.setdefault("installed_fw", "1.0.0-beta.1")
    return G.find_release(gh, PUB, plugin_version=PRE, include_prerelease=True, cache=cache,
                          **{"installed_fw": kw.pop("installed_fw"), **kw})


def test_prerelease_plugin_uses_the_feed_when_rate_limited(gh, cache):
    gh.publish(PRE, PRE_IMG, doc=manifest_doc(PRE_IMG, PRE, min_plugin_version="0.0.1"))
    feed(gh, "plugin-v1.0.0-beta.2", f"fw-v{PRE}", "plugin-v1.0.0-beta.1")   # a plugin release comes first
    r = pre_find(gh, cache)
    assert r.tag == f"fw-v{PRE}" and r.manifest.version == PRE
    assert r.bin_url == dl_url(f"fw-v{PRE}", f"inkterface-ee05-{PRE}.bin")
    assert r.page_url == f"https://github.com/{G.REPO}/releases/tag/fw-v{PRE}"
    assert cache.limited is not None
    assert all(not u.startswith(LATEST) for u, _ in gh.calls)   # latest never points at a pre-release
    assert gh.calls[-3][0] == FEED
    assert G.download_image(gh, r) == PRE_IMG


def test_the_newest_semver_wins_whatever_the_feed_order(gh):
    for v in ("1.0.0-beta.2", "1.0.0-beta.10", "1.0.0-alpha.1"):
        gh.publish(v, PRE_IMG, doc=manifest_doc(PRE_IMG, v, min_plugin_version="0.0.1"))
    feed(gh, "fw-v1.0.0-beta.2", "fw-v1.0.0-beta.10", "fw-v1.0.0-alpha.1")
    assert pre_find(gh, installed_fw="1.0.0-alpha.1").tag == "fw-v1.0.0-beta.10"


def test_stable_plugin_without_a_usable_latest_takes_the_newest_stable_tag_from_the_feed(gh):
    for v in ("1.2.0", "1.1.0", "1.3.0-beta.1"):
        gh.publish(v, IMG if v != "1.3.0-beta.1" else PRE_IMG, **({} if v != "1.3.0-beta.1" else
                   {"doc": manifest_doc(PRE_IMG, v)}))
    feed(gh, "plugin-v2.0.0", "fw-v1.3.0-beta.1", "fw-v1.1.0", "fw-v1.2.0")   # latest/download 404s: not set up
    r = find(gh)
    assert r.tag == "fw-v1.2.0"                                  # a pre-release is never offered to a stable plugin
    assert LATEST + "manifest.json" in [u for u, _ in gh.calls]  # tried first, then the feed


def test_stable_plugin_with_a_working_latest_does_not_read_the_feed(gh):
    latest_routes(gh)
    assert find(gh).tag == "fw-v1.2.0"
    assert all(u != FEED for u, _ in gh.calls)


def test_the_feed_path_keeps_the_policy_checks(gh):
    gh.publish(PRE, PRE_IMG, doc=manifest_doc(PRE_IMG, PRE, min_plugin_version="0.0.1"))
    feed(gh, f"fw-v{PRE}")
    assert pre_find(gh, installed_fw=PRE) is None                                  # up to date
    with pytest.raises(E.Downgrade):
        pre_find(gh, installed_fw="2.0.0")
    gh.publish(PRE, PRE_IMG, doc=manifest_doc(PRE_IMG, PRE, min_plugin_version="9.0.0"))
    with pytest.raises(E.PluginTooOld):
        pre_find(gh)


def test_a_broken_newest_feed_release_is_never_replaced_by_an_older_one(gh):
    gh.publish("1.0.0-beta.1", PRE_IMG, doc=manifest_doc(PRE_IMG, "1.0.0-beta.1", min_plugin_version="0.0.1"))
    feed(gh, "fw-v1.0.0-beta.2", "fw-v1.0.0-beta.1")   # beta.2 has no manifest yet (404)
    with pytest.raises(E.RateLimited):
        pre_find(gh, installed_fw="0.9.0")
    assert all("beta.1" not in u for u, _ in gh.calls)


@pytest.mark.parametrize("seed", [OTHER_SEED])
def test_feed_path_is_signature_gated(gh, seed):
    gh.publish(PRE, PRE_IMG, seed=seed, doc=manifest_doc(PRE_IMG, PRE, min_plugin_version="0.0.1"))
    feed(gh, f"fw-v{PRE}")
    with pytest.raises(E.BadSignature):                 # another key
        pre_find(gh)
    gh.publish(PRE, PRE_IMG, doc=manifest_doc(PRE_IMG, PRE, min_plugin_version="0.0.1"))
    good = gh.routes[dl_url(f"fw-v{PRE}", "manifest.json")]
    gh.routes[dl_url(f"fw-v{PRE}", "manifest.json")] = good.replace(b"Faster", b"Slower")
    with pytest.raises(E.BadSignature):                 # tampered
        pre_find(gh)
    gh.routes[dl_url(f"fw-v{PRE}", "manifest.json")] = good
    gh.routes[dl_url(f"fw-v{PRE}", "manifest.sig")] = b"\0" * 64
    with pytest.raises(E.BadSignature):                 # bad signature bytes
        pre_find(gh)
    gh.routes[dl_url(f"fw-v{PRE}", "manifest.sig")] = sign_doc(manifest_doc(PRE_IMG, PRE, min_plugin_version="0.0.1"))[1]
    with pytest.raises(E.NoTrustKey):
        G.find_release(gh, None, plugin_version=PRE, installed_fw="1.0.0-beta.1", include_prerelease=True)


def test_feed_tag_must_match_the_signed_version(gh):
    gh.publish("1.0.0-beta.3", PRE_IMG, doc=manifest_doc(PRE_IMG, "1.0.0-beta.3", min_plugin_version="0.0.1"))
    for n in ("manifest.json", "manifest.sig"):   # the beta.3 release is served under the beta.4 tag
        gh.routes[dl_url("fw-v1.0.0-beta.4", n)] = gh.routes[dl_url("fw-v1.0.0-beta.3", n)]
    feed(gh, "fw-v1.0.0-beta.4")
    with pytest.raises(E.BadManifest, match="beta.4"):
        pre_find(gh)


def test_signature_is_checked_before_the_manifest_is_read(gh):
    gh.publish(PRE, PRE_IMG, doc=manifest_doc(PRE_IMG, PRE), sig=b"\0" * 64)
    gh.routes[dl_url(f"fw-v{PRE}", "manifest.json")] = b"{ not json at all"   # unsigned garbage
    feed(gh, f"fw-v{PRE}")
    with pytest.raises(E.BadSignature):   # not BadManifest: nothing is parsed before the signature passes
        pre_find(gh)


@pytest.mark.parametrize("raw", [
    b"", b"not xml at all", b"\xff\xfe\x00<link", b"<feed></feed>", b"<feed><entry></entry></feed>",
    b'<link rel="alternate" href="https://github.com/other/repo/releases/tag/fw-v1.0.0-beta.2"/>',   # another repo
    b'<link rel="alternate" href="http://github.com/FliesWithWind/inkterface/releases/tag/fw-v1.0.0-beta.2"/>',  # http
    b'<link href="https://evil.example/FliesWithWind/inkterface/releases/tag/fw-v1.0.0-beta.2"/>',
    b'<link href="https://github.com/FliesWithWind/inkterface/releases/tag/fw-vnot.semver"/>',
    b'<link href="https://github.com/FliesWithWind/inkterface/releases/tag/plugin-v1.0.0-beta.2"/>',
    b'<link href="https://github.com/FliesWithWind/inkterface/releases/tag/fw-v1.0.0-beta.2/../x"/>',
    b'<link href="https://github.com/FliesWithWind/inkterface/releases/tag/fw-v1.0.0-beta.2?x=1"/>',
    b"<link " + b"x" * 5000,
    b'<link href="https://github.com/FliesWithWind/inkterface/releases/tag/fw-v1.0.0-beta.2\n"/>',   # trailing newline
    b'<link href="https://github.com/FliesWithWind/inkterface/releases/tag/fw-v1.0.0-beta.2\r\n"/>',
    b'<link href="https://github.com/FliesWithWind/inkterface/releases/tag/fw-v1.0.0-beta.2 "/>',
    b'<![CDATA[<link href="https://github.com/FliesWithWind/inkterface/releases/tag/fw-v1.0.0-beta.2"/>]]>',
    b'<!-- <link href="https://github.com/FliesWithWind/inkterface/releases/tag/fw-v1.0.0-beta.2"/> -->',
    b'<![CDATA[ never closed <link href="https://github.com/FliesWithWind/inkterface/releases/tag/fw-v1.0.0-beta.2"/>',
])
def test_a_malformed_feed_reports_the_rate_limit(gh, raw):
    gh.publish(PRE, PRE_IMG, doc=manifest_doc(PRE_IMG, PRE, min_plugin_version="0.0.1"))
    feed(gh, raw=raw)
    with pytest.raises(E.RateLimited) as e:
        pre_find(gh)
    assert e.value.retry_at == 1893456000.0
    assert not any("/releases/download/" in u for u, _ in gh.calls)   # nothing was fetched from a forged tag


def test_forged_links_in_cdata_and_comments_are_ignored_but_real_ones_next_to_them_are_not(gh):
    for v in ("1.0.0-beta.2", "1.0.0-beta.9"):
        gh.publish(v, PRE_IMG, doc=manifest_doc(PRE_IMG, v, min_plugin_version="0.0.1"))
    forged = ('<![CDATA[<link href="https://github.com/%s/releases/tag/fw-v1.0.0-beta.9"/>]]>'
              '<!-- <link href="https://github.com/%s/releases/tag/fw-v1.0.0-beta.9"/> -->') % (G.REPO, G.REPO)
    feed(gh, raw=f"<feed>{forged}{entry('fw-v1.0.0-beta.2')}<!-- a -->{forged}</feed>".encode())
    assert pre_find(gh, installed_fw="1.0.0-beta.1").tag == "fw-v1.0.0-beta.2"
    assert all("beta.9" not in u for u, _ in gh.calls)


def test_strip_inert_is_exact():
    assert G._strip_inert("a<!--x-->b<![CDATA[y]]>c<!--z") == "abc"
    assert G._strip_inert("a<![CDATA[<!-- ]]>b-->c") == "ab-->c"   # a comment opener inside CDATA is CDATA
    assert G._strip_inert("plain") == "plain" and G._strip_inert("") == ""


@pytest.mark.parametrize("unit", [b"<link ", b'<link href="', b'href="', b"<!--", b"<![CDATA[", b"<link <!-- ", b"<link href='x' <"])
def test_a_hostile_feed_of_the_maximum_size_parses_fast(gh, unit):
    import time
    raw = (unit * (G.MAX_FEED // len(unit)))[:G.MAX_FEED]
    feed(gh, raw=raw)
    t = time.perf_counter()
    with pytest.raises(E.RateLimited):
        pre_find(gh)
    assert time.perf_counter() - t < 0.5


def test_a_semver_with_a_trailing_newline_or_space_is_rejected():
    from inkterface_core.ota import manifest as M
    for v in ("1.0.0\n", "1.0.0-beta.2\n", "1.0.0\r\n", "1.0.0 "):
        with pytest.raises(ValueError):
            M.semver(v)


def test_urllib_fetch_turns_an_invalid_url_into_a_network_error(monkeypatch):
    import http.client

    def boom(*a, **k):
        raise http.client.InvalidURL("URL can't contain control characters")

    monkeypatch.setattr(G.urllib.request, "urlopen", boom)
    with pytest.raises(E.NetworkError):
        G.urllib_fetch("https://github.com/x", 10)


def test_an_oversized_feed_reports_the_rate_limit(gh):
    gh.publish(PRE, PRE_IMG, doc=manifest_doc(PRE_IMG, PRE, min_plugin_version="0.0.1"))
    feed(gh, raw=entry(f"fw-v{PRE}").encode() + b" " * G.MAX_FEED)
    with pytest.raises(E.RateLimited):
        pre_find(gh)
    assert gh.calls[1] == (FEED, G.MAX_FEED)   # the cap is what is passed to fetch


def test_feed_over_http_is_never_requested():
    sent = []

    def fetch(url, n, headers=None):
        sent.append(url)
        return G.Response(403, b"", {"x-ratelimit-remaining": "0"}) if "api.github.com" in url else G.Response(404)

    with pytest.raises(E.RateLimited):
        G.find_release(fetch, PUB, plugin_version=PRE, installed_fw="", include_prerelease=True, repo="a/b")
    assert all(u.startswith("https://") for u in sent) and "https://github.com/a/b/releases.atom" in sent


def test_no_network_at_all_reports_the_rate_limit(gh):
    gh.routes[LIST_URL] = LIMITED
    gh.routes[FEED] = E.NetworkError("offline")
    with pytest.raises(E.RateLimited) as e:
        pre_find(gh)
    assert e.value.retry_at == 1893456000.0
    gh.routes[FEED] = G.Response(502)
    with pytest.raises(E.RateLimited):
        pre_find(gh)
    gh.routes[FEED] = LIMITED          # github.com limiting the feed too
    with pytest.raises(E.RateLimited):
        pre_find(gh)


def test_a_cached_listing_still_comes_before_the_feed(gh, cache):
    gh.listing([gh.publish("1.2.0", IMG)], etag='"a"')
    find(gh, cache)
    gh.routes[LIST_URL] = LIMITED
    gh.calls.clear()
    assert find(gh, cache).tag == "fw-v1.2.0" and all(u != FEED for u, _ in gh.calls)


def test_latest_download_missing_reports_the_rate_limit(gh):
    gh.routes[LIST_URL] = LIMITED          # e.g. the newest release is a plugin release: no manifest there -> 404
    with pytest.raises(E.RateLimited) as e:
        find(gh)
    assert e.value.retry_at == 1893456000.0
    gh.routes[LATEST + "manifest.json"] = E.NetworkError("offline")
    with pytest.raises(E.RateLimited):
        find(gh)


# --- headers ----------------------------------------------------------------------------------
def test_retry_after_beats_reset_and_both_are_carried(gh):
    gh.routes[LIST_URL] = G.Response(403, headers={"retry-after": "90", "x-ratelimit-reset": "1893456000"})
    with pytest.raises(E.RateLimited) as e:
        find(gh)
    assert (e.value.retry_after, e.value.retry_at) == (90.0, 1893456000.0)
    gh.routes[LIST_URL] = G.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "soon"})
    with pytest.raises(E.RateLimited) as e:
        find(gh)
    assert (e.value.retry_after, e.value.retry_at) == (None, None)


def test_plain_403_is_not_a_rate_limit(gh):
    gh.routes[LIST_URL] = G.Response(403, headers={"x-ratelimit-remaining": "12"})
    with pytest.raises(E.BadResponse):
        find(gh)
