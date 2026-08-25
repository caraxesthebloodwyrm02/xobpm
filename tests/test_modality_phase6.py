"""Phase 6 — modality.py 49%→70%: peripheral header readers flipped last."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from xobpm.measure import MeasureError
from xobpm.modality import (
    ADAPTERS,
    DIMENSION_AUDIO,
    DIMENSION_CODE,
    DIMENSION_VISUAL,
    _jpeg_dimensions,
    _riff_fmt,
    read_any,
    read_audio,
    read_code,
    read_visual,
)


# ── _jpeg_dimensions ───────────────────────────────────────────────
def test_jpeg_dimensions_valid():
    # SOI + SOF0 (0xC0) with width 32 height 16
    data = b"\xff\xd8" + b"\xff\xc0\x00\x0b\x08\x00\x10\x00\x20\x01\x01\x11\x00" + b"\xff\xd9"
    w, h = _jpeg_dimensions(data)
    assert w == 32 and h == 16


def test_jpeg_missing_soi():
    with pytest.raises(MeasureError, match="missing SOI"):
        _jpeg_dimensions(b"\x00\x00\xff\xc0")


def test_jpeg_no_sof():
    data = b"\xff\xd8" + b"\xff\xe0\x00\x04\x00\x00" + b"\xff\xd9"
    with pytest.raises(MeasureError, match="no SOF"):
        _jpeg_dimensions(data)


def test_jpeg_truncated_sof():
    data = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00"
    with pytest.raises(MeasureError):
        _jpeg_dimensions(data)


# ── read_visual ────────────────────────────────────────────────────
def test_read_visual_jpeg(tmp_path: Path):
    data = b"\xff\xd8" + b"\xff\xc0\x00\x0b\x08\x00\x10\x00\x20\x01\x01\x11\x00" + b"\xff\xd9"
    # pad to known size for bits_per_pixel
    data = data + b"\x00" * 1000
    p = tmp_path / "a.jpg"
    p.write_bytes(data)
    rec = read_visual(p)
    assert rec.values["width"] == 32
    assert rec.values["height"] == 16
    assert rec.probe == "visual"
    assert rec.dimension == DIMENSION_VISUAL
    # medium is unmeasured per the medium trap
    assert any("medium" in u for u in rec.unmeasured)


def test_read_visual_non_jpeg(tmp_path: Path):
    p = tmp_path / "b.png"
    p.write_bytes(b"\x89PNG" + b"\x00" * 100)
    rec = read_visual(p)
    assert any("dimensions" in u for u in rec.unmeasured)


def test_read_visual_jpeg_corrupt(tmp_path: Path):
    p = tmp_path / "c.jpg"
    p.write_bytes(b"\xff\xd8\xff\xd9")  # no SOF
    rec = read_visual(p)
    assert any("dimensions" in u for u in rec.unmeasured)


def test_read_visual_missing_file(tmp_path: Path):
    p = tmp_path / "missing.jpg"
    with pytest.raises(MeasureError):
        read_visual(p)


# ── _riff_fmt / read_audio ─────────────────────────────────────────
def _make_wav(tmp_path: Path, channels=2, rate=44100, bits=16, data_bytes=1000) -> Path:
    # RIFF header
    fmt_body = struct.pack("<HHIIHH", 1, channels, rate, rate * channels * bits // 8, channels * bits // 8, bits)
    fmt_chunk = b"fmt " + struct.pack("<I", 16) + fmt_body
    data_chunk = b"data" + struct.pack("<I", data_bytes) + b"\x00" * data_bytes
    # RIFF size = 4 (WAVE) + fmt_chunk + data_chunk
    riff_size = 4 + len(fmt_chunk) + len(data_chunk)
    header = b"RIFF" + struct.pack("<I", riff_size) + b"WAVE"
    p = tmp_path / "a.wav"
    p.write_bytes(header + fmt_chunk + data_chunk)
    return p


def test_riff_fmt_valid():
    import struct as s

    fmt_body = s.pack("<HHIIHH", 1, 2, 44100, 176400, 4, 16)
    fmt_chunk = b"fmt " + s.pack("<I", 16) + fmt_body
    data_chunk = b"data" + s.pack("<I", 100) + b"\x00" * 100
    data = b"RIFF" + s.pack("<I", 4 + len(fmt_chunk) + len(data_chunk)) + b"WAVE" + fmt_chunk + data_chunk
    fmt = _riff_fmt(data)
    assert fmt["channels"] == 2
    assert fmt["sample_rate"] == 44100


def test_riff_fmt_no_fmt():
    with pytest.raises(MeasureError, match="no fmt"):
        _riff_fmt(b"RIFF\x00\x00\x00\x00WAVE" + b"data\x00\x00\x00\x00")


def test_riff_fmt_not_riff():
    with pytest.raises(MeasureError, match="not a RIFF"):
        _riff_fmt(b"BAD!")


def test_read_audio_wav(tmp_path: Path):
    p = _make_wav(tmp_path)
    rec = read_audio(p)
    assert rec.values["channels"] == 2
    assert rec.values["sample_rate"] == 44100
    assert "duration_s" in rec.values
    assert rec.dimension == DIMENSION_AUDIO


def test_read_audio_non_wav(tmp_path: Path):
    p = tmp_path / "b.mp3"
    p.write_bytes(b"\x00" * 100)
    rec = read_audio(p)
    assert any("format" in u for u in rec.unmeasured)


def test_read_audio_wav_no_data_bytes(tmp_path: Path):
    # fmt without data chunk -> duration unmeasured within first 4096 bytes
    import struct as s

    fmt_body = s.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    fmt_chunk = b"fmt " + s.pack("<I", 16) + fmt_body
    # include a small JUNK instead of data
    data = b"RIFF" + s.pack("<I", 4 + len(fmt_chunk)) + b"WAVE" + fmt_chunk
    p = tmp_path / "nodata.wav"
    p.write_bytes(data)
    rec = read_audio(p)
    assert any("duration" in u for u in rec.unmeasured)


def test_read_audio_missing_file(tmp_path: Path):
    p = tmp_path / "missing.wav"
    with pytest.raises(MeasureError):
        read_audio(p)


def test_read_audio_float_format(tmp_path: Path):
    import struct as s

    # IEEE float tag 0x0003
    fmt_body = s.pack("<HHIIHH", 0x0003, 1, 44100, 176400, 4, 32)
    fmt_chunk = b"fmt " + s.pack("<I", 16) + fmt_body
    data_chunk = b"data" + s.pack("<I", 100) + b"\x00" * 100
    data = b"RIFF" + s.pack("<I", 4 + len(fmt_chunk) + len(data_chunk)) + b"WAVE" + fmt_chunk + data_chunk
    p = tmp_path / "float.wav"
    p.write_bytes(data)
    rec = read_audio(p)
    assert rec.values["encoding"] == "float"


# ── read_code ──────────────────────────────────────────────────────
def test_read_code_utf8(tmp_path: Path):
    p = tmp_path / "a.py"
    p.write_text("hello\nworld\n", encoding="utf-8")
    rec = read_code(p)
    assert rec.values["lines"] == 2
    assert rec.values["chars"] == 12
    assert rec.dimension == DIMENSION_CODE


def test_read_code_not_utf8(tmp_path: Path):
    p = tmp_path / "b.py"
    p.write_bytes(b"\xff\xfe\xfd")
    rec = read_code(p)
    assert any("utf-8" in u for u in rec.unmeasured)


def test_read_code_missing(tmp_path: Path):
    p = tmp_path / "missing.py"
    with pytest.raises(MeasureError):
        read_code(p)


def test_read_code_empty(tmp_path: Path):
    p = tmp_path / "empty.py"
    p.write_text("", encoding="utf-8")
    rec = read_code(p)
    assert rec.values["longest_line"] == 0


# ── read_any dispatch ──────────────────────────────────────────────
def test_read_any_unknown_suffix(tmp_path: Path):
    p = tmp_path / "a.xyz"
    p.write_text("x")
    rec = read_any(p)
    assert rec.probe == "unknown"
    assert rec.dimension == 0


def test_read_any_jpeg_dispatch(tmp_path: Path):
    data = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x10\x00\x20\x01\x01\x11\x00\xff\xd9"
    p = tmp_path / "c.jpg"
    p.write_bytes(data)
    rec = read_any(p)
    assert rec.probe == "visual"


def test_read_any_wav_dispatch(tmp_path: Path):
    p = _make_wav(tmp_path)
    rec = read_any(p)
    assert rec.probe == "audio"


def test_read_any_code_dispatch(tmp_path: Path):
    p = tmp_path / "d.toml"
    p.write_text("x=1")
    rec = read_any(p)
    assert rec.probe == "code"


def test_adapters_registry():
    assert ".jpg" in ADAPTERS and ".wav" in ADAPTERS and ".py" in ADAPTERS
