import numpy as np
import pytest

from plan2rgb import (
    planar_to_interleaved,
    python_per_pixel,
    reference_planar_to_interleaved,
)
from plan2rgb._plan2rgb import planar_to_interleaved as _kernel

ORDERS_3 = ("RGB", "BGR")
ORDERS_4 = ("RGBA", "BGRA")


def make_planes(height, width, channels, bits, seed=0, max_fill=None):
    rng = np.random.default_rng(seed)
    dtype = np.uint8 if bits <= 8 else np.uint16
    cap = (1 << bits) - 1 if max_fill is None else max_fill
    return [rng.integers(0, cap + 1, size=(height, width), dtype=dtype)
            for _ in range(channels)]


@pytest.mark.parametrize("order", ORDERS_3 + ORDERS_4)
@pytest.mark.parametrize("in_bits,out_bits", [
    (8, 8), (10, 10), (12, 12), (16, 16),
    (10, 8), (8, 10), (12, 16), (16, 12), (1, 16), (16, 1),
])
def test_matches_high_precision_reference(order, in_bits, out_bits):
    # Odd width and height so tail pixels / the last row are exercised.
    channels = 4 if order in ORDERS_4 else 3
    planes = make_planes(7, 13, channels, in_bits, seed=in_bits + out_bits)
    got = planar_to_interleaved(
        planes, order=order, in_bits=in_bits, out_bits=out_bits
    )
    expected = reference_planar_to_interleaved(
        planes, order=order, in_bits=in_bits, out_bits=out_bits
    )
    assert got.shape == expected.shape
    assert got.dtype == expected.dtype
    assert np.array_equal(got, expected)


@pytest.mark.parametrize("bits", [1, 2, 5, 8, 9, 12, 14, 16])
def test_within_one_quantization_level(bits):
    out_bits = 8
    planes = make_planes(3, 5, 3, bits, seed=42)
    got = planar_to_interleaved(
        planes, order="RGB", in_bits=bits, out_bits=out_bits
    )
    expected = reference_planar_to_interleaved(
        planes, order="RGB", in_bits=bits, out_bits=out_bits
    )
    assert np.all(np.abs(got.astype(np.int32) - expected.astype(np.int32)) <= 1)


def test_channel_order_and_alpha_layout():
    r = np.array([[1]], dtype=np.uint8)
    g = np.array([[2]], dtype=np.uint8)
    b = np.array([[3]], dtype=np.uint8)
    a = np.array([[4]], dtype=np.uint8)

    assert np.array_equal(
        planar_to_interleaved([r, g, b], order="RGB"),
        np.array([[1, 2, 3]], dtype=np.uint8),
    )
    assert np.array_equal(
        planar_to_interleaved([r, g, b], order="BGR"),
        np.array([[3, 2, 1]], dtype=np.uint8),
    )
    assert np.array_equal(
        planar_to_interleaved([r, g, b, a], order="RGBA"),
        np.array([[1, 2, 3, 4]], dtype=np.uint8),
    )
    assert np.array_equal(
        planar_to_interleaved([r, g, b, a], order="BGRA"),
        np.array([[3, 2, 1, 4]], dtype=np.uint8),
    )


def test_row_column_organization_with_tail_blocks():
    # Width and height deliberately odd; last row/column must land correctly.
    planes = make_planes(5, 11, 3, 8, seed=7)
    got = planar_to_interleaved(planes, order="RGB")
    for y in range(5):
        for x in range(11):
            assert tuple(got[y, x * 3:x * 3 + 3]) == (
                int(planes[0][y, x]),
                int(planes[1][y, x]),
                int(planes[2][y, x]),
            )
    # The final row is fully populated, not shifted or partially written.
    y = 4
    assert got[y].sum() == sum(int(plane[y].sum()) for plane in planes)


def test_last_row_error_invalidates_speedup_claim():
    # An out-of-range sample placed on the very last row must still raise.
    planes = make_planes(4, 4, 3, 10, seed=3)
    planes[2][3, 3] = 1024  # above the 10-bit maximum, on the last row.
    out = np.zeros((4, 12), dtype=np.uint16)
    with pytest.raises(ValueError):
        _kernel(planes, out, "RGB", 10, 10)
    with pytest.raises(ValueError):
        planar_to_interleaved(planes, order="RGB", in_bits=10, out_bits=10)


@pytest.mark.parametrize("height,width", [(0, 4), (4, 0), (0, 0)])
def test_empty_images(height, width):
    planes = [np.empty((height, width), dtype=np.uint8) for _ in range(3)]
    got = planar_to_interleaved(planes, order="RGB")
    assert got.shape == (height, width * 3)

    out = np.empty((height, width * 3), dtype=np.uint8)
    got2 = planar_to_interleaved(planes, out=out, order="RGB")
    assert got2 is out


def test_preallocated_output_is_used_and_filled():
    planes = make_planes(3, 6, 4, 8, seed=11)
    out = np.zeros((3, 24), dtype=np.uint8)
    result = planar_to_interleaved(planes, out=out, order="RGBA")
    assert result is out
    expected = reference_planar_to_interleaved(
        planes, order="RGBA", in_bits=8, out_bits=8
    )
    assert np.array_equal(out, expected)


def test_in_range_check_never_skipped():
    planes = make_planes(2, 2, 3, 10, seed=5)
    planes[0][0, 0] = 1024  # above 10-bit max
    with pytest.raises(ValueError):
        planar_to_interleaved(planes, order="RGB", in_bits=10, out_bits=10)


def test_no_approximate_quantization_exact_half_up():
    # 10 -> 8 bit: 512 maps to 128 (127.82... rounded half up).
    planes = [np.array([[512]], dtype=np.uint16) for _ in range(3)]
    got = planar_to_interleaved(planes, in_bits=10, out_bits=8)
    assert int(got[0, 0]) == 128
    # Exhaustively check every input level against the Fraction reference.
    full = [np.arange(1024, dtype=np.uint16).reshape(32, 32) for _ in range(3)]
    got = planar_to_interleaved(full, in_bits=10, out_bits=8)
    expected = reference_planar_to_interleaved(
        full, in_bits=10, out_bits=8
    )
    assert np.array_equal(got, expected)


def test_invalid_shapes_and_dtypes():
    good = np.zeros((2, 2), dtype=np.uint8)
    bad_shape = np.zeros((2, 3), dtype=np.uint8)
    with pytest.raises(ValueError):
        planar_to_interleaved([good, good, bad_shape])
    with pytest.raises(ValueError):
        planar_to_interleaved([good, good])  # wrong plane count
    with pytest.raises(ValueError):
        planar_to_interleaved([good, good, good], order="RGBA")
    with pytest.raises(ValueError):
        planar_to_interleaved(
            [good, good, good], order="RGB", in_bits=17, out_bits=8
        )
    wrong_dtype = good.astype(np.uint16)
    with pytest.raises((TypeError, ValueError)):
        planar_to_interleaved(
            [wrong_dtype, wrong_dtype, wrong_dtype], in_bits=8, out_bits=8
        )


def test_output_shape_mismatch_rejected():
    planes = make_planes(2, 2, 3, 8, seed=1)
    out = np.zeros((2, 5), dtype=np.uint8)
    with pytest.raises(ValueError):
        planar_to_interleaved(planes, out=out)


def test_mixed_widths_and_alpha_not_displaced():
    # Alpha position must remain correct even when a row ends mid-block.
    planes = make_planes(3, 7, 4, 12, seed=21)
    got = planar_to_interleaved(planes, order="BGRA", in_bits=12, out_bits=12)
    expected = reference_planar_to_interleaved(
        planes, order="BGRA", in_bits=12, out_bits=12
    )
    assert np.array_equal(got, expected)
    for y in range(3):
        for x in range(7):
            assert int(got[y, x * 4 + 3]) == int(planes[3][y, x])


def test_python_baseline_agrees():
    planes = make_planes(4, 9, 4, 10, seed=99)
    got = planar_to_interleaved(
        planes, order="RGBA", in_bits=10, out_bits=8
    )
    baseline = python_per_pixel(
        planes, order="RGBA", in_bits=10, out_bits=8
    )
    assert np.array_equal(got, baseline)


def test_strided_input_columns():
    rng = np.random.default_rng(1)
    base = [
        rng.integers(0, 1024, size=(5, 15), dtype=np.uint16)
        for _ in range(3)
    ]
    strided = [plane[:, ::3] for plane in base]
    got = planar_to_interleaved(strided, order="BGR", in_bits=10, out_bits=10)
    expected = reference_planar_to_interleaved(
        strided, order="BGR", in_bits=10, out_bits=10
    )
    assert np.array_equal(got, expected)


def test_extreme_quantization_values():
    for bits in (1, 2, 8, 12, 16):
        extrema = np.array([[0, (1 << bits) - 1]], dtype=(
            np.uint8 if bits <= 8 else np.uint16))
        planes = [extrema.copy() for _ in range(3)]
        got = planar_to_interleaved(
            planes, order="RGB", in_bits=bits, out_bits=8
        )
        expected = reference_planar_to_interleaved(
            planes, order="RGB", in_bits=bits, out_bits=8
        )
        assert np.array_equal(got, expected)
        assert int(got[0, 0]) == 0  # first pixel, red channel
        assert int(got[0, 3]) == 255  # second pixel starts at column 3


def test_one_pixel_all_orders_and_depths():
    for order in ORDERS_3 + ORDERS_4:
        channels = 4 if order in ORDERS_4 else 3
        for bits in (8, 16):
            dtype = np.uint8 if bits <= 8 else np.uint16
            planes = [
                np.full((1, 1), (1 << bits) - 1, dtype=dtype)
                for _ in range(channels)
            ]
            got = planar_to_interleaved(
                planes, order=order, in_bits=bits, out_bits=bits
            )
            assert got.shape == (1, channels)
            assert np.all(got == (1 << bits) - 1)
