"""OCR model files: pinned URLs and SHA-256, downloaded once (no user data is sent).

RapidOCR ships a Chinese-first recognition model that drops spaces between English
words; the English PP-OCRv3 model keeps them, which masking and extraction need.
If the download is not possible (offline), RapidOCR's bundled model is used instead.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("findoc.ocr")


@dataclass(frozen=True)
class ModelFile:
    name: str
    url: str
    sha256: str


EN_REC = ModelFile(
    "en_PP-OCRv3_rec_infer.onnx",
    "https://huggingface.co/SWHL/RapidOCR/resolve/1cfba2e90fc938db55889873735088de210cc173/"
    "PP-OCRv3/en_PP-OCRv3_rec_infer.onnx",
    "ef7abd8bd3629ae57ea2c28b425c1bd258a871b93fd2fe7c433946ade9b5d9ea",
)
EN_KEYS = ModelFile(
    "en_dict.txt",
    "https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/release/2.7/ppocr/utils/en_dict.txt",
    "5662df9d2d03f0e8ca0d3b0649d6acbab904b6a14b3d3521463c71c37c668ce3",
)
MODEL_FILES = (EN_REC, EN_KEYS)

_lock = threading.Lock()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def models_present(models_dir: Path) -> bool:
    return all((models_dir / m.name).is_file() for m in MODEL_FILES)


def ensure_models(models_dir: Path, allow_download: bool = True) -> bool:
    """Make sure the English model files exist and match their hashes."""
    with _lock:
        models_dir.mkdir(parents=True, exist_ok=True)
        for m in MODEL_FILES:
            path = models_dir / m.name
            if path.is_file() and _sha256(path) == m.sha256:
                continue
            if not allow_download:
                return False
            tmp = path.with_suffix(path.suffix + ".part")
            try:
                log.info("downloading OCR model %s", m.name)
                with urllib.request.urlopen(m.url, timeout=60) as resp, tmp.open("wb") as f:
                    while chunk := resp.read(1 << 16):
                        f.write(chunk)
                if _sha256(tmp) != m.sha256:
                    raise ValueError(f"checksum mismatch for {m.name}")
                tmp.replace(path)
            except Exception as exc:
                tmp.unlink(missing_ok=True)
                log.warning("OCR model %s unavailable (%s); using the bundled model", m.name, exc)
                return False
        return True
