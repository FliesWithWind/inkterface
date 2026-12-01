"""Property-based tests for the USB frame codec (requirements 1.5 and 1.7)."""
import pytest

pytest.importorskip("hypothesis")  # optional: a bare `pip install pytest` still runs the rest of the suite

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

from inkterface_core import proto as P  # noqa: E402

PBT = settings(
    max_examples=50,
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)

JUNK = st.binary(max_size=8).filter(lambda g: P.SYNC not in g)


@PBT
@given(st.integers(0, 255), st.integers(0, 255), st.binary(max_size=P.MAX_PAYLOAD))
def test_roundtrip(t, s, p):
    assert P.Decoder().feed(P.encode(t, s, p)) == [P.Frame(t, s, p)]


@PBT
@given(st.integers(0, 255), st.integers(0, 255), st.binary(max_size=P.MAX_PAYLOAD), st.data())
def test_single_byte_corruption_rejected(t, s, p, data):
    frame = P.encode(t, s, p)
    i = data.draw(st.integers(0, len(frame) - 1))
    v = data.draw(st.integers(1, 255))
    corrupted = bytearray(frame)
    corrupted[i] ^= v
    assert P.Frame(t, s, p) not in P.Decoder().feed(bytes(corrupted))


@PBT
@given(st.integers(0, 255), st.integers(0, 255), st.binary(max_size=P.MAX_PAYLOAD), st.data())
def test_truncated_frame_yields_nothing(t, s, p, data):
    frame = P.encode(t, s, p)
    k = data.draw(st.integers(0, len(frame) - 1))
    d = P.Decoder()
    assert d.feed(frame[:k]) == []
    assert d.feed(frame[k:]) == [P.Frame(t, s, p)]  # streaming resume


@PBT
@given(st.data())
def test_streaming_split_equals_oneshot(data):
    n = data.draw(st.integers(1, 4))
    frames = [
        P.Frame(
            data.draw(st.integers(0, 255)),
            data.draw(st.integers(0, 255)),
            data.draw(st.binary(max_size=P.MAX_PAYLOAD)),
        )
        for _ in range(n)
    ]
    parts = []
    for i, f in enumerate(frames):
        parts.append(P.encode(f.type, f.seq, f.payload))
        if i < n - 1:
            parts.append(data.draw(JUNK))  # garbage that holds no SYNC
    stream = b"".join(parts)
    cuts = sorted(data.draw(st.lists(st.integers(0, len(stream)), max_size=8)))
    chunks, start = [], 0
    for c in cuts:
        if c > start:
            chunks.append(stream[start:c])
            start = c
    if start < len(stream):
        chunks.append(stream[start:])
    d = P.Decoder()
    out = []
    for chunk in chunks:
        out += d.feed(chunk)
    assert out == frames
    assert P.Decoder().feed(stream) == frames  # chunked == one-shot == original


@PBT
@given(st.binary(max_size=600))
def test_decoder_never_fabricates(data):
    for f in P.Decoder().feed(data):
        assert P.encode(f.type, f.seq, f.payload) in data
