"""Intake checks (pipeline step 2): real file type, size, page and pixel limits.

Pure logic on bytes. `inspect()` parses untrusted files, so the worker runs it in an
isolated process with a time limit (see backend/worker/sandbox.py).
"""

from __future__ import annotations

import io
import struct
from dataclasses import dataclass
from enum import StrEnum


class FileKind(StrEnum):
    PDF = "pdf"
    JPEG = "jpeg"
    PNG = "png"
    WEBP = "webp"
    HEIC = "heic"


EXTENSION = {
    FileKind.PDF: "pdf",
    FileKind.JPEG: "jpg",
    FileKind.PNG: "png",
    FileKind.WEBP: "webp",
    FileKind.HEIC: "heic",
}
MIME = {
    FileKind.PDF: "application/pdf",
    FileKind.JPEG: "image/jpeg",
    FileKind.PNG: "image/png",
    FileKind.WEBP: "image/webp",
    FileKind.HEIC: "image/heic",
}
HEIC_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"}
SNIFF_BYTES = 32


def sniff(head: bytes) -> FileKind | None:
    """Real file type from magic bytes; the filename and declared type are ignored."""
    if head.startswith(b"%PDF-"):
        return FileKind.PDF
    if head.startswith(b"\xff\xd8\xff"):
        return FileKind.JPEG
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return FileKind.PNG
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return FileKind.WEBP
    if head[4:8] == b"ftyp" and head[8:12] in HEIC_BRANDS:
        return FileKind.HEIC
    return None


@dataclass(frozen=True)
class IntakeLimits:
    max_bytes: int
    max_pages: int
    max_pixels: int


@dataclass(frozen=True)
class Inspection:
    pages: int
    width: int | None = None
    height: int | None = None


class IntakeRejected(Exception):
    """The file breaks an intake rule. The message is shown to the user."""


def check_size(size: int, limits: IntakeLimits) -> None:
    if size == 0:
        raise IntakeRejected("The file is empty.")
    if size > limits.max_bytes:
        raise IntakeRejected(
            f"File is {size / 1_048_576:.1f} MB; the limit is {limits.max_bytes // 1_048_576} MB."
        )


def inspect(data: bytes, kind: FileKind, limits: IntakeLimits) -> Inspection:
    """Parse just enough of the file to count pages / read dimensions, and apply limits."""
    if kind is FileKind.PDF:
        insp = _inspect_pdf(data)
        if insp.pages > limits.max_pages:
            raise IntakeRejected(
                f"PDF has {insp.pages} pages; the limit is {limits.max_pages}. "
                "Split it into separate bills."
            )
        return insp
    insp = _inspect_heic(data) if kind is FileKind.HEIC else _inspect_image(data, limits)
    assert insp.width is not None and insp.height is not None
    if insp.width * insp.height > limits.max_pixels:
        mp = insp.width * insp.height / 1_000_000
        raise IntakeRejected(
            f"Image is {mp:.0f} megapixels; the limit is {limits.max_pixels // 1_000_000}."
        )
    return insp


def _inspect_pdf(data: bytes) -> Inspection:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise IntakeRejected("This PDF is password-protected. Remove the password.") from exc
        raise IntakeRejected("This PDF is damaged or not a real PDF.") from exc
    try:
        pages = len(pdf)
    finally:
        pdf.close()
    if pages == 0:
        raise IntakeRejected("This PDF has no pages.")
    return Inspection(pages=pages)


def _inspect_image(data: bytes, limits: IntakeLimits) -> Inspection:
    from PIL import Image, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = limits.max_pixels
    try:
        with Image.open(io.BytesIO(data)) as im:  # reads the header only
            width, height = im.size
            im.verify()
    except Image.DecompressionBombError as exc:
        raise IntakeRejected("Image is too large to process safely.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise IntakeRejected("This image is damaged or not a real image.") from exc
    return Inspection(pages=1, width=width, height=height)


def _inspect_heic(data: bytes) -> Inspection:
    """Largest 'ispe' (image spatial extent) box in the HEIF meta tree."""
    sizes = list(_ispe_sizes(data, 0, len(data), depth=0))
    if not sizes:
        raise IntakeRejected("This HEIC photo is damaged or unsupported.")
    width, height = max(sizes, key=lambda wh: wh[0] * wh[1])
    return Inspection(pages=1, width=width, height=height)


_CONTAINERS = {b"meta": 4, b"iprp": 0, b"ipco": 0}  # box type -> bytes to skip (full box)


def _ispe_sizes(data: bytes, start: int, end: int, depth: int) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    pos = start
    while pos + 8 <= end and depth < 8:
        size, box = struct.unpack(">I4s", data[pos : pos + 8])
        header = 8
        if size == 1 and pos + 16 <= end:
            size = struct.unpack(">Q", data[pos + 8 : pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            break
        body = pos + header
        if box == b"ispe" and body + 12 <= pos + size:
            found.append(struct.unpack(">II", data[body + 4 : body + 12]))
        elif box in _CONTAINERS:
            found += _ispe_sizes(data, body + _CONTAINERS[box], pos + size, depth + 1)
        pos += size
    return found
