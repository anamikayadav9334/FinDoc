"""Image clean-up before OCR (pipeline step 3): resize, crop to the paper, deskew,
stretch contrast on dim photos. Pure computation on arrays (OpenCV + NumPy)."""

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
    contrast_stretched: bool = False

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


def _paper_region(gray: Image) -> Any | None:
    """The bright paper on a darker background: its outline, if clearly present."""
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
    return cv2.convexHull(biggest)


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


def _rotation(shape: tuple[int, ...], angle: float) -> tuple[Any, tuple[int, int]]:
    h, w = shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    return m, (nw, nh)


def _rotate(img: Image, angle: float, fill: int) -> Image:
    m, size = _rotation(img.shape, angle)
    out = cv2.warpAffine(img, m, size, flags=cv2.INTER_CUBIC, borderValue=(fill, fill, fill))
    return out.astype(np.uint8)


DIM_RANGE = 150  # 1st-99th percentile spread below this: a dim, washed-out photo


def _stretch_if_dim(gray: Image) -> tuple[Image, bool]:
    """Linear contrast stretch for dim photos only. Local equalisation (CLAHE) was
    measured to hurt OCR on clear photos (93.2% -> 89.4% key-value recall), so no."""
    lo, hi = np.percentile(gray, [1, 99])
    if hi - lo >= DIM_RANGE or hi <= lo:
        return gray, False
    out = np.clip((gray.astype(np.float32) - lo) * (255.0 / (hi - lo)), 0, 255)
    return out.astype(np.uint8), True


def prepare(img_bgr: Image) -> tuple[Image, PrepInfo]:
    """Clean a page image for OCR. Returns a 3-channel image and what was done."""
    img, scale = _resize(img_bgr)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    cropped = False
    skew = 0.0
    paper = _paper_region(gray)
    if paper is not None:
        # A photo of paper: the paper's outline gives the tilt exactly. Straighten, then
        # crop to the paper with a generous margin (a shadowed edge of the paper can look
        # like background, so never cut tight and never blank anything out).
        skew = _normalise_angle(cv2.minAreaRect(paper)[2])
        if not MIN_DESKEW_DEG <= abs(skew) <= MAX_DESKEW_DEG:
            skew = 0.0
        fill = int(
            np.median(np.asarray(gray[: max(1, gray.shape[0] // 50), :], dtype=np.uint8))
        )  # background tone
        m, _ = _rotation(gray.shape, skew)
        if skew:
            gray = _rotate(gray, skew, fill=fill)
        pts = cv2.transform(paper.reshape(-1, 1, 2).astype(np.float32), m)
        x, y, bw, bh = cv2.boundingRect(pts.astype(np.int32))
        pad_x, pad_y = int(bw * 0.06) + 20, int(bh * 0.06) + 20
        gray = gray[max(y - pad_y, 0) : y + bh + pad_y, max(x - pad_x, 0) : x + bw + pad_x]
        cropped = True
    else:
        # A scan or screenshot: measure the tilt from the text lines.
        skew = _text_skew(gray)
        if MIN_DESKEW_DEG <= abs(skew) <= MAX_DESKEW_DEG:
            gray = _rotate(gray, skew, fill=255)
        else:
            skew = 0.0

    gray, stretched = _stretch_if_dim(gray)
    out = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR).astype(np.uint8)
    return out, PrepInfo(
        scale=round(scale, 4),
        cropped=cropped,
        deskew_deg=round(skew, 2),
        contrast_stretched=stretched,
    )
