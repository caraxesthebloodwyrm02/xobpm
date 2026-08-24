"""Modality adapters: read a medium's header, emit a dimensional record.

Three adapters, one schema. A photograph, a WAV and a text file are all
measurable in the same units because each adapter reports the *same* dimensional
fields and puts everything it could not determine into ``unmeasured``.

Every reader here parses headers directly from bytes — stdlib only, no decode of
the payload. Reading a JPEG's SOF marker is a few hundred bytes; decoding the
image is megabytes and a dependency. The measurement does not need the pixels.

**The medium trap.** ``bits_per_pixel`` is a real compositional-complexity
signal when encoder and dimensions are held constant: an image with more visual
structure compresses worse. It is *not* a depth metric across media. An oil
painting on visible canvas weave carries enormous high-frequency texture and
lands far above every photograph in the same set — while having no depth planes
at all. So :func:`read_visual` reports ``bits_per_pixel`` and refuses to name a
depth class, recording the medium question in ``unmeasured`` instead. That is
the worked example for why the ``unmeasured`` discipline exists.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, Final

from .measure import MeasureError, Record

# JPEG Start-Of-Frame markers carrying dimensions. SOF0/1/2 are baseline,
# extended-sequential and progressive; the rest are arithmetic-coded or
# hierarchical variants this reader does not claim to handle.
_SOF_MARKERS: Final[frozenset[int]] = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)

#: WAV format tag for 32-bit float PCM, as opposed to 0x0001 integer PCM.
_WAVE_FORMAT_IEEE_FLOAT: Final[int] = 0x0003
_WAVE_FORMAT_EXTENSIBLE: Final[int] = 0xFFFE

TEXT_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".py", ".js", ".css", ".html", ".toml", ".md", ".json", ".sh", ".txt"}
)

# Which lens each medium answers to. Visual is planar (a photograph is measured
# across a surface); audio and code are linear (a duration, a character count).
DIMENSION_VISUAL: Final[int] = 2
DIMENSION_AUDIO: Final[int] = 1
DIMENSION_CODE: Final[int] = 1


# ---------------------------------------------------------------------------
# Visual
# ---------------------------------------------------------------------------


def _jpeg_dimensions(data: bytes) -> tuple[int, int]:
    """Width and height from the first SOF marker.

    Walks the marker chain rather than scanning for a byte pattern, so a
    dimension-shaped sequence inside EXIF thumbnail data cannot be mistaken for
    the frame header.
    """
    if len(data) < 4 or data[0:2] != b"\xff\xd8":
        raise MeasureError("not a JPEG: missing SOI marker")
    i = 2
    end = len(data)
    while i < end - 1:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        i += 2
        # Standalone markers carry no length payload.
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            continue
        if i + 2 > end:
            break
        (seg_len,) = struct.unpack(">H", data[i : i + 2])
        if marker in _SOF_MARKERS:
            if i + 7 > end:
                raise MeasureError("truncated SOF segment")
            height, width = struct.unpack(">HH", data[i + 3 : i + 7])
            return width, height
        i += seg_len
    raise MeasureError("no SOF marker found; dimensions undeterminable")


def read_visual(path: Path | str) -> Record:
    """Measure one image from its header.

    Emits dimensions, aspect ratio, byte size and derived bits-per-pixel.
    Deliberately emits **no** depth or medium class — see the module docstring.
    """
    p = Path(path)
    rec = Record(probe="visual", dimension=DIMENSION_VISUAL, subject=p.name)
    try:
        data = p.read_bytes()
    except OSError as exc:
        raise MeasureError(f"cannot read {p.name}: {exc}") from exc

    size = len(data)
    rec.values["bytes"] = size

    suffix = p.suffix.lower()
    if suffix not in (".jpg", ".jpeg"):
        rec.note_unmeasured(
            "dimensions",
            f"no header reader for {suffix or 'extensionless'} files; "
            "only JPEG SOF is parsed",
        )
        rec.note_unmeasured("bits_per_pixel", "requires dimensions")
        return rec

    try:
        width, height = _jpeg_dimensions(data)
    except MeasureError as exc:
        rec.note_unmeasured("dimensions", str(exc))
        rec.note_unmeasured("bits_per_pixel", "requires dimensions")
        return rec

    pixels = width * height
    rec.values["width"] = width
    rec.values["height"] = height
    rec.values["pixels"] = pixels
    rec.values["aspect_ratio"] = round(width / height, 4) if height else 0.0
    rec.values["bits_per_pixel"] = round(size * 8 / pixels, 4) if pixels else 0.0

    # The medium question. bits_per_pixel alone cannot separate a densely
    # textured painting from a densely occluded photograph, and the difference
    # decides whether the number means depth or surface. Nothing in the header
    # answers it, so it is reported rather than guessed.
    rec.note_unmeasured(
        "medium",
        "not derivable from a JPEG header; bits_per_pixel measures encoded "
        "density, which reads as depth only within a single medium",
    )
    return rec


# ---------------------------------------------------------------------------
# Audio
# ---------------------------------------------------------------------------


def _riff_fmt(data: bytes) -> dict[str, Any]:
    """Parse the ``fmt `` chunk of a RIFF/WAVE file."""
    if len(data) < 12 or data[0:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise MeasureError("not a RIFF/WAVE file")
    i = 12
    end = len(data)
    fmt: dict[str, Any] = {}
    data_bytes: int | None = None
    while i + 8 <= end:
        chunk_id = data[i : i + 4]
        (chunk_size,) = struct.unpack("<I", data[i + 4 : i + 8])
        body = i + 8
        if chunk_id == b"fmt " and body + 16 <= end:
            tag, channels, rate, _byte_rate, _align, bits = struct.unpack(
                "<HHIIHH", data[body : body + 16]
            )
            fmt = {
                "format_tag": tag,
                "channels": channels,
                "sample_rate": rate,
                "bit_depth": bits,
            }
        elif chunk_id == b"data":
            data_bytes = chunk_size
        # Chunks are word-aligned; an odd size carries a pad byte.
        i = body + chunk_size + (chunk_size & 1)
    if not fmt:
        raise MeasureError("no fmt chunk found")
    if data_bytes is not None:
        fmt["data_bytes"] = data_bytes
    return fmt


def read_audio(path: Path | str) -> Record:
    """Measure one audio file from its RIFF header.

    Emits sample rate, bit depth, channels and duration. Emits **no** class
    label — duration alone cannot distinguish a long track from a session
    export, and the distinction is a judgement about intent.
    """
    p = Path(path)
    rec = Record(probe="audio", dimension=DIMENSION_AUDIO, subject=p.name)
    try:
        size = p.stat().st_size
    except OSError as exc:
        raise MeasureError(f"cannot stat {p.name}: {exc}") from exc
    rec.values["bytes"] = size

    if p.suffix.lower() != ".wav":
        rec.note_unmeasured(
            "format",
            f"no header reader for {p.suffix or 'extensionless'} files; "
            "only RIFF/WAVE is parsed",
        )
        return rec

    # The fmt chunk sits near the start; reading the whole file would mean
    # holding hundreds of megabytes to learn a sample rate.
    try:
        with p.open("rb") as fh:
            head = fh.read(4096)
    except OSError as exc:
        raise MeasureError(f"cannot read {p.name}: {exc}") from exc

    try:
        fmt = _riff_fmt(head)
    except MeasureError as exc:
        rec.note_unmeasured("format", str(exc))
        return rec

    rec.values["sample_rate"] = fmt["sample_rate"]
    rec.values["bit_depth"] = fmt["bit_depth"]
    rec.values["channels"] = fmt["channels"]
    rec.values["encoding"] = (
        "float" if fmt["format_tag"] == _WAVE_FORMAT_IEEE_FLOAT
        else "extensible" if fmt["format_tag"] == _WAVE_FORMAT_EXTENSIBLE
        else "pcm"
    )

    frame_bytes = fmt["channels"] * (fmt["bit_depth"] // 8)
    data_bytes = fmt.get("data_bytes")
    if data_bytes is not None and frame_bytes and fmt["sample_rate"]:
        rec.values["duration_s"] = round(
            data_bytes / frame_bytes / fmt["sample_rate"], 2
        )
    else:
        rec.note_unmeasured(
            "duration_s",
            "data chunk size not found within the first 4096 bytes",
        )
    return rec


# ---------------------------------------------------------------------------
# Code
# ---------------------------------------------------------------------------


def read_code(path: Path | str) -> Record:
    """Measure one text file in the length dimension.

    The 1D lens: bytes, lines, chars, longest line. This is the dimension that
    answers frontmatter budget questions, where an off-by-one character matters.
    """
    p = Path(path)
    rec = Record(probe="code", dimension=DIMENSION_CODE, subject=p.name)
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise MeasureError(f"cannot read {p.name}: {exc}") from exc

    rec.values["bytes"] = len(raw)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        rec.note_unmeasured("chars", f"not utf-8 decodable: {exc.reason}")
        rec.note_unmeasured("lines", "requires a decoded text body")
        return rec

    lines = text.splitlines()
    rec.values["chars"] = len(text)
    rec.values["lines"] = len(lines)
    rec.values["longest_line"] = max((len(x) for x in lines), default=0)
    return rec


#: Suffix → adapter. The dispatch table :func:`read_any` consults.
ADAPTERS: Final[dict[str, Any]] = {
    ".jpg": read_visual,
    ".jpeg": read_visual,
    ".wav": read_audio,
    **{s: read_code for s in TEXT_SUFFIXES},
}


def read_any(path: Path | str) -> Record:
    """Dispatch to the adapter for this file's suffix.

    An unknown suffix is not an error — it produces a record whose every
    dimensional field is unmeasured, with the reason. The caller still gets a
    valid record and can see exactly why it is empty.
    """
    p = Path(path)
    adapter = ADAPTERS.get(p.suffix.lower())
    if adapter is None:
        rec = Record(probe="unknown", dimension=0, subject=p.name)
        rec.note_unmeasured(
            "everything",
            f"no adapter registered for {p.suffix or 'extensionless'} files",
        )
        return rec
    return adapter(p)
