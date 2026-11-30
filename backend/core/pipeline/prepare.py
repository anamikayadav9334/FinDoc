"""Image clean-up before OCR (pipeline step 3): resize, crop to the paper, deskew,
raise contrast. Pure computation on arrays (OpenCV + NumPy)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

Image = NDArray[Any]

MAX_SIDE = 2200
MIN_SIDE = 1000
MAX_DESKEW_DEG = 15.0
MIN_DESKEW_DEG = 0.3


@dataclass(frozen=True)
class PrepInfo:
    scale: float
    cropped: bool
    deskew_deg: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _resize(img: Image) -> tuple[Image, float]:
    h, w = img.shape[:2]
    longest = max(h, w)
    if longest > MAX_SIDE:
        scale = MAX_SIDE / longest
        interp = cv2.INTER_AREA
    elif longest < MIN_SIDE:
        scale = MIN_SIDE / longest
        interp = cv2.INTER_CUBIC
    else:
        return img, 1.0
    out = cv2.resize(img, (round(w * scale), round(h * scale)), interpolation=interp)
    return out.astype(np.uint8), scale


def _normalise_angle(angle: float) -> float:
    """minAreaRect angles -> the smallest rotation in (-45, 45]."""
    while angle > 45:
        angle -= 90
    while angle <= -45:
        angle += 90
    return angle


def _paper_region(gray: Image) -> tuple[Any, float] | None:
    """The bright paper on a darker background: its min-area rectangle, if clear."""
    h, w = gray.shape
    blur = cv2.GaussianBlur(gray, (7, 7), 0)
    _, mask = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    biggest = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(biggest)
    if not 0.2 * w * h < area < 0.97 * w * h:
        return None  # no distinct paper edge (a scan or a screenshot)
    rect = cv2.minAreaRect(biggest)
    return rect, _normalise_angle(rect[2])


def _text_skew(gray: Image) -> float:
    """Skew of the text lines: dilate text horizontally into bars, average their angles."""
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    bars = cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_RECT, (31, 3)))
    contours, _ = cv2.findContours(bars, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    angles, weights = [], []
    for c in contours:
        (_, _), (rw, rh), ang = cv2.minAreaRect(c)
        long_side, short_side = max(rw, rh), min(rw, rh)
        if long_side < 60 or long_side < 4 * short_side:
            continue  # not a text line
        a = _normalise_angle(ang)
        if abs(a) <= MAX_DESKEW_DEG:
            angles.append(a)
            weights.append(long_side)
    if not angles:
        return 0.0
    return float(np.average(angles, weights=weights))


def _rotate(img: Image, angle: float, fill: int) -> Image:
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    out = cv2.warpAffine(img, m, (nw, nh), flags=cv2.INTER_CUBIC, borderValue=(fill, fill, fill))
    return out.astype(np.uint8)


def prepare(img_bgr: Image) -> tuple[Image, PrepInfo]:
    """Clean a page image for OCR. Returns a 3-channel image and what was done."""
    img, scale = _resize(img_bgr)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    cropped = False
    paper = _paper_region(gray)
    if paper is not None:
        (cx, cy), (rw, rh), _ = paper[0]
        # Generous crop around the (possibly tilted) paper; deskew happens next.
        size = max(rw, rh)
        x0, y0 = max(int(cx - size / 2 - 40), 0), max(int(cy - size / 2 - 40), 0)
        x1, y1 = (
            min(int(cx + size / 2 + 40), gray.shape[1]),
            min(int(cy + size / 2 + 40), gray.shape[0]),
        )
        gray = gray[y0:y1, x0:x1]
        cropped = True

    skew = _text_skew(gray)
    if MIN_DESKEW_DEG <= abs(skew) <= MAX_DESKEW_DEG:
        gray = _rotate(gray, skew, fill=255)
    else:
        skew = 0.0

    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    out = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR).astype(np.uint8)
    return out, PrepInfo(scale=round(scale, 4), cropped=cropped, deskew_deg=round(skew, 2))
