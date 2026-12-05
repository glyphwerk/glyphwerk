"""Round-trip and error-path tests for the GBA BIOS LZ77 codec (issue #2)."""
import pytest

from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77


def _backreferences(stream: bytes) -> list[tuple[int, int]]:
    """Decode just enough of a Type-0x10 stream to list ``(length, disp)`` copies."""
    target = stream[1] | (stream[2] << 8) | (stream[3] << 16)
    produced = 0
    pos = 4
    refs: list[tuple[int, int]] = []
    while produced < target:
        flags = stream[pos]
        pos += 1
        for bit in range(8):
            if produced >= target:
                break
            if flags & (0x80 >> bit):
                b1, b2 = stream[pos], stream[pos + 1]
                pos += 2
                length = (b1 >> 4) + 3
                disp = (((b1 & 0x0F) << 8) | b2) + 1
                refs.append((length, disp))
                produced += length
            else:
                pos += 1
                produced += 1
    return refs


@pytest.mark.parametrize("raw", [b"", b"A", b"ABC", b"eighteen bytes!!!!", b"\x00" * 64])
def test_round_trip_returns_input_and_compressed_length(raw):
    packed = compress_lz77(raw)
    decoded, consumed = decompress_lz77(packed)
    assert decoded == raw
    assert consumed == len(packed)


def test_round_trip_long_run_and_repeating_pattern():
    cases = [
        b"\x7F" * 1000,
        bytes(range(256)) * 4,
        b"ABCABCABC" * 37,
        (b"glyphwerk-" * 50) + b"\xFF",
    ]
    for raw in cases:
        packed = compress_lz77(raw)
        decoded, consumed = decompress_lz77(packed)
        assert decoded == raw
        assert consumed == len(packed)


def test_vram_safe_never_emits_displacement_one():
    packed = compress_lz77(b"AB" * 200, vram_safe=True)
    refs = _backreferences(packed)
    assert refs
    assert all(disp >= 2 for _, disp in refs)


def test_decompress_at_offset_returns_compressed_length_from_offset():
    packed = compress_lz77(b"offset stream")
    buffer = b"\x00\x01\x02" + packed
    decoded, consumed = decompress_lz77(buffer, offset=3)
    assert decoded == b"offset stream"
    assert consumed == len(packed)


@pytest.mark.parametrize(
    "stream",
    [
        b"\x11\x04\x00\x00",  # wrong header byte
        b"\x10",  # truncated header
        bytes([0x10, 0x04, 0x00, 0x00, 0x80, 0x00, 0x00]),  # copy before start of output
    ],
)
def test_invalid_streams_raise_value_error(stream):
    with pytest.raises(ValueError):
        decompress_lz77(stream)


def test_truncated_payload_raises_value_error():
    packed = compress_lz77(b"hello world, this needs a payload")
    with pytest.raises(ValueError):
        decompress_lz77(packed[:-2])
