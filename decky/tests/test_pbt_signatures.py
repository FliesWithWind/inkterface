"""Property-based tests for the Ed25519 release signing path (requirement 8.2)."""
import json

import pytest

pytest.importorskip("hypothesis")  # optional: a bare `pip install pytest` still runs the rest of the suite

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

from inkterface_core import proto as P  # noqa: E402
from inkterface_core.catalog import index as CI  # noqa: E402
from inkterface_core.ota import ed25519, manifest as M  # noqa: E402

PBT = settings(
    max_examples=25,
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)

SEED32 = st.binary(min_size=32, max_size=32)


def _manifest_raw() -> bytes:
    doc = {
        "version": "1.2.0",
        "protocol_version": P.PROTO_VER,
        "sha256": "ab" * 32,  # sha256 of a fake image; 64 lowercase hex
        "size": 1234,
        "min_plugin_version": "1.0.0",
        "changelog": "Small.",  # kept short so bit-flip examples stay fast
    }
    return json.dumps(doc, indent=2).encode()


RAW = _manifest_raw()


def _flip(data: bytes, bit: int) -> bytes:
    out = bytearray(data)
    out[bit // 8] ^= 1 << (bit % 8)
    return bytes(out)


@PBT
@given(SEED32, st.binary(max_size=200))
def test_valid_pair_verifies(seed, msg):
    pub = ed25519.publickey(seed)
    assert ed25519.verify(pub, msg, ed25519.sign(seed, msg)) is True
    m = M.verify_and_parse(RAW, ed25519.sign(seed, RAW), pub)
    assert m.version == "1.2.0"


@PBT
@given(SEED32, st.binary(min_size=1, max_size=200), st.data())
def test_any_single_bit_flip_in_message_rejected(seed, msg, data):
    pub = ed25519.publickey(seed)
    sig = ed25519.sign(seed, msg)
    assert ed25519.verify(pub, _flip(msg, data.draw(st.integers(0, 8 * len(msg) - 1))), sig) is False


@PBT
@given(SEED32, st.binary(max_size=200), st.data())
def test_any_single_bit_flip_in_signature_rejected(seed, msg, data):
    pub = ed25519.publickey(seed)
    sig = ed25519.sign(seed, msg)
    assert ed25519.verify(pub, msg, _flip(sig, data.draw(st.integers(0, 511)))) is False


@PBT
@given(SEED32, st.data())
def test_manifest_bit_flip_rejected(seed, data):
    pub = ed25519.publickey(seed)
    sig = ed25519.sign(seed, RAW)
    with pytest.raises(M.BadSignature):
        M.verify_and_parse(_flip(RAW, data.draw(st.integers(0, 8 * len(RAW) - 1))), sig, pub)


@PBT
@given(SEED32, st.binary(max_size=200))
def test_malleable_s_plus_q_rejected(seed, msg):
    # S and S+q are the same point on the curve, so a verifier without the S < q check would accept both
    q = 2**252 + 27742317777372353535851937790883648493
    sig = ed25519.sign(seed, msg)
    s = int.from_bytes(sig[32:], "little")
    forged = sig[:32] + (s + q).to_bytes(32, "little")
    assert ed25519.verify(ed25519.publickey(seed), msg, forged) is False


@PBT
@given(SEED32, st.integers(1, 2**256 - 1), st.binary(max_size=200))
def test_wrong_key_rejected(seed_a, delta, msg):
    seed_b = bytes(a ^ d for a, d in zip(seed_a, delta.to_bytes(32, "little")))  # nonzero xor: always another seed
    assert ed25519.verify(ed25519.publickey(seed_b), msg, ed25519.sign(seed_a, msg)) is False


# --- screen catalog index (catalog/index.py), same signature rule with its own key -----------
CATALOG_RAW = json.dumps(
    {"schema": CI.SCHEMA_VERSION, "serial": 7, "generated": "2026-12-01T00:00:00Z", "screens": []},
    indent=1,
    sort_keys=True,
).encode()


@PBT
@given(SEED32, st.data())
def test_catalog_index_bit_flip_rejected(seed, data):
    pub = ed25519.publickey(seed)
    sig = ed25519.sign(seed, CATALOG_RAW)
    assert CI.verify_and_parse(CATALOG_RAW, sig, pub).serial == 7
    with pytest.raises(CI.CatalogError):
        CI.verify_and_parse(_flip(CATALOG_RAW, data.draw(st.integers(0, 8 * len(CATALOG_RAW) - 1))), sig, pub)
    with pytest.raises(CI.CatalogError):
        CI.verify_and_parse(CATALOG_RAW, _flip(sig, data.draw(st.integers(0, 511))), pub)
