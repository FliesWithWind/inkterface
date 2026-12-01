"""Property-based tests for the dirty-rect diff (requirements 2.2 and 2.3)."""
import random

import pytest

pytest.importorskip("hypothesis")  # optional: a bare `pip install pytest` still runs the rest of the suite

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

from inkterface_core import diff as D  # noqa: E402
from inkterface_core import proto as P  # noqa: E402

# A full frame is 38880 bytes, more than one hypothesis example can draw from raw bytes,
# so each frame is a small random block repeated to full size, then perturbed by a few
# byte edits and aligned rectangle fills. The base stays small and shrinks fast; the
# edits make the two frames of a pair differ in arbitrary places.
BLOCK = st.binary(min_size=1, max_size=2048)

PBT = settings(
    max_examples=50,
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
RARE = settings(
    max_examples=1,
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
EDITS = st.lists(st.tuples(st.integers(0, D.FB_BYTES - 1), st.integers(1, 255)), max_size=40)


def _fill_in_frame(col, row):
    # draw width/height so the fill stays inside the frame (no filter, so no give-ups)
    return st.tuples(
        st.just(col),
        st.just(row),
        st.integers(1, D.STRIDE - col),
        st.integers(1, min(32, D.HEIGHT - row)),
        st.integers(1, 255),
    )


FILL = st.tuples(st.integers(0, D.STRIDE - 1), st.integers(0, D.HEIGHT - 1)).flatmap(
    lambda cr: _fill_in_frame(*cr)
)
FILLS = st.lists(FILL, max_size=4)


def _frame(block: bytes) -> bytes:
    return (block * (D.FB_BYTES // len(block) + 1))[:D.FB_BYTES]


def _apply(base, edits, fills):
    fb = bytearray(base)
    for c, y, w, h, v in fills:
        for i in range(h):
            row = (y + i) * D.STRIDE + c
            fb[row : row + w] = bytes(b ^ v for b in fb[row : row + w])
    for idx, v in edits:
        fb[idx] ^= v
    return bytes(fb)


FRAME = BLOCK.map(_frame)
PAIR = st.tuples(BLOCK, EDITS, FILLS, EDITS, FILLS).map(
    lambda t: (_apply(_frame(t[0]), t[1], t[2]), _apply(_frame(t[0]), t[3], t[4]))
)


def _apply_rects(prev, new):
    out = bytearray(prev)
    for x, y, w, h in D.diff_rects(prev, new):
        bits = D.crop(new, (x, y, w, h))
        n = w // 8
        for i in range(h):
            row = (y + i) * D.STRIDE + x // 8
            out[row : row + n] = bits[i * n : (i + 1) * n]
    return bytes(out)


@PBT
@given(PAIR)
def test_apply_rects_reproduces_new(pair):
    prev, new = pair
    assert _apply_rects(prev, new) == new


@PBT
@given(PAIR)
def test_rects_in_bounds_and_aligned(pair):
    for x, y, w, h in D.diff_rects(pair[0], pair[1]):
        assert x % 8 == 0 and w % 8 == 0
        assert w > 0 and h > 0
        assert x >= 0 and y >= 0
        assert x + w <= D.WIDTH and y + h <= D.HEIGHT
        assert w // 8 * h + 8 <= P.MAX_PAYLOAD  # fits one RECT frame


@PBT
@given(FRAME)
def test_identical_frames_emit_nothing(f):
    assert D.diff_rects(f, f) == []


@PBT
@given(PAIR)
def test_no_overlap(pair):
    rects = D.diff_rects(pair[0], pair[1])
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            ax, ay, aw, ah = rects[i]
            bx, by, bw, bh = rects[j]
            assert not (ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah)


@PBT
@given(
    st.integers(0, D.HEIGHT - 201),
    st.integers(100, 200),
    st.integers(0, D.STRIDE - 1),
    st.integers(0, D.STRIDE - 1),
    st.integers(1, 255),
    st.integers(1, 255),
)
def test_distant_single_byte_changes_stay_separate(row, gap, ca, cb, va, vb):
    # economy: merging two lone bytes 100+ rows apart would cost far more than a second RECT
    prev = D.blank()
    new = bytearray(prev)
    new[row * D.STRIDE + ca] ^= va
    new[(row + gap) * D.STRIDE + cb] ^= vb
    rects = D.diff_rects(prev, bytes(new))
    assert rects == [(ca * 8, row, 8, 1), (cb * 8, row + gap, 8, 1)]


def test_last_byte_diff_one_rect():
    prev = D.blank()
    new = bytearray(prev)
    new[D.FB_BYTES - 1] = 0xFF
    assert D.diff_rects(prev, bytes(new)) == [(D.WIDTH - 8, D.HEIGHT - 1, 8, 1)]


@RARE
@given(st.binary(min_size=16, max_size=16), st.binary(min_size=16, max_size=16))
def test_fully_random_pair(seed_a, seed_b):
    # genuinely uniform random frames, seeded by hypothesis so the run stays deterministic
    prev = random.Random(seed_a).randbytes(D.FB_BYTES)
    new = random.Random(seed_b).randbytes(D.FB_BYTES)
    assert _apply_rects(prev, new) == new
