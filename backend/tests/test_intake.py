from __future__ import annotations

import io
import os
import struct
import time

import pytest
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from backend.core.pipeline.intake import (
    FileKind,
    IntakeLimits,
    IntakeRejected,
    check_size,
    inspect,
    sniff,
)
from backend.worker.sandbox import SandboxCrashed, SandboxTimeout, run_isolated

LIMITS = IntakeLimits(max_bytes=20 * 1_048_576, max_pages=10, max_pixels=40_000_000)


def make_pdf(pages: int) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf)
    for i in range(pages):
        c.drawString(72, 720, f"page {i + 1}")
        c.showPage()
    c.save()
    return buf.getvalue()


def make_image(fmt: str, size: tuple[int, int] = (64, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, "white").save(buf, fmt)
    return buf.getvalue()


def make_heic(width: int, height: int) -> bytes:
    def box(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I4s", 8 + len(body), kind) + body

    ispe = box(b"ispe", b"\x00\x00\x00\x00" + struct.pack(">II", width, height))
    meta = box(b"meta", b"\x00\x00\x00\x00" + box(b"iprp", box(b"ipco", ispe)))
    return box(b"ftyp", b"heic\x00\x00\x00\x00mif1heic") + meta


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (b"%PDF-1.7\n...", FileKind.PDF),
        (b"\xff\xd8\xff\xe0\x00\x10JFIF", FileKind.JPEG),
        (b"\x89PNG\r\n\x1a\n\x00\x00", FileKind.PNG),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", FileKind.WEBP),
        (b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", FileKind.HEIC),
        (b"MZ\x90\x00 an exe", None),
        (b"<html><script>", None),
        (b"PK\x03\x04 zip", None),
    ],
)
def test_sniff_uses_magic_bytes(data: bytes, kind: FileKind | None) -> None:
    assert sniff(data) == kind


def test_pdf_page_count_and_limit() -> None:
    assert inspect(make_pdf(3), FileKind.PDF, LIMITS).pages == 3
    with pytest.raises(IntakeRejected, match="11 pages; the limit is 10"):
        inspect(make_pdf(11), FileKind.PDF, LIMITS)


def test_damaged_pdf_rejected() -> None:
    with pytest.raises(IntakeRejected, match="damaged"):
        inspect(b"%PDF-1.7\nnot really a pdf", FileKind.PDF, LIMITS)


@pytest.mark.parametrize(
    ("fmt", "kind"), [("PNG", FileKind.PNG), ("JPEG", FileKind.JPEG), ("WEBP", FileKind.WEBP)]
)
def test_image_dimensions(fmt: str, kind: FileKind) -> None:
    insp = inspect(make_image(fmt, (640, 480)), kind, LIMITS)
    assert (insp.pages, insp.width, insp.height) == (1, 640, 480)


def test_image_pixel_limit_blocks_decompression_bombs() -> None:
    small = IntakeLimits(max_bytes=LIMITS.max_bytes, max_pages=10, max_pixels=100_000)
    with pytest.raises(IntakeRejected):
        inspect(make_image("PNG", (1000, 1000)), FileKind.PNG, small)


def test_truncated_image_rejected() -> None:
    data = make_image("PNG", (300, 300))
    with pytest.raises(IntakeRejected, match="damaged"):
        inspect(data[:60], FileKind.PNG, LIMITS)


def test_heic_dimensions_from_header() -> None:
    insp = inspect(make_heic(4032, 3024), FileKind.HEIC, LIMITS)
    assert (insp.width, insp.height) == (4032, 3024)
    with pytest.raises(IntakeRejected, match="megapixels"):
        inspect(make_heic(10000, 10000), FileKind.HEIC, LIMITS)
    with pytest.raises(IntakeRejected):
        inspect(make_heic(1, 1)[:20], FileKind.HEIC, LIMITS)


def test_size_limits() -> None:
    with pytest.raises(IntakeRejected, match="empty"):
        check_size(0, LIMITS)
    with pytest.raises(IntakeRejected, match="limit is 20 MB"):
        check_size(21 * 1_048_576, LIMITS)


# ---------------------------------------------------------------- sandbox


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _die() -> None:
    os._exit(3)


def test_sandbox_returns_result_and_reraises() -> None:
    assert run_isolated(inspect, make_pdf(2), FileKind.PDF, LIMITS, timeout=30).pages == 2
    with pytest.raises(IntakeRejected):
        run_isolated(inspect, make_pdf(11), FileKind.PDF, LIMITS, timeout=30)


def test_sandbox_timeout_kills_child() -> None:
    start = time.monotonic()
    with pytest.raises(SandboxTimeout):
        run_isolated(_sleep, 30, timeout=1)
    assert time.monotonic() - start < 10


def test_sandbox_crash_is_contained() -> None:
    with pytest.raises(SandboxCrashed):
        run_isolated(_die, timeout=30)


def test_sandbox_recovers_after_timeout_and_crash() -> None:
    with pytest.raises(SandboxTimeout):
        run_isolated(_sleep, 30, timeout=1)
    assert run_isolated(inspect, make_pdf(1), FileKind.PDF, LIMITS, timeout=30).pages == 1
    with pytest.raises(SandboxCrashed):
        run_isolated(_die, timeout=30)
    assert run_isolated(inspect, make_pdf(2), FileKind.PDF, LIMITS, timeout=30).pages == 2
