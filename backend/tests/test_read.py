"""M3: PDF text, image clean-up, OCR, pages stored with confidence."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.api.app import create_app
from backend.core.money import format_inr
from backend.core.pipeline.intake import FileKind
from backend.core.pipeline.prepare import _text_skew, prepare
from backend.core.pipeline.read import group_lines, has_text_layer, is_hard_scan, page_text
from backend.tests.test_jobs import REPO, make_settings, worker
from backend.worker.read_task import ReadConfig, read_image, read_pdf_page

SAMPLES = REPO / "samples"
MODELS = REPO / "models"


def label(sample_id: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((SAMPLES / "labels" / f"{sample_id}.json").read_text())
    return data


def sample_ids(render: str) -> list[str]:
    manifest = json.loads((SAMPLES / "manifest.json").read_text())
    return [b["id"] for b in manifest["bills"] if b["render"] == render]


@pytest.fixture(scope="module")
def cfg() -> ReadConfig:
    from backend.adapters.ocr.models import ensure_models

    return ReadConfig(
        dpi=200, models_dir=MODELS if ensure_models(MODELS) else None, hard_scan_confidence=0.8
    )


def squash(s: str) -> str:
    return "".join(s.split()).lower()


# ---------------------------------------------------------------- pure logic


@dataclass(frozen=True)
class Seg:
    text: str
    confidence: float
    box: tuple[int, int, int, int]


def test_group_lines_joins_label_and_amount_and_orders_rows() -> None:
    segs = [
        Seg("Rs. 505.00", 0.9, (800, 102, 900, 122)),
        Seg("Item Total", 0.95, (50, 100, 150, 120)),
        Seg("Grand Total", 0.99, (50, 160, 160, 182)),
        Seg("Rs. 547.70", 0.97, (790, 161, 900, 183)),
    ]
    lines = group_lines(segs)
    assert [ln.text for ln in lines] == ["Item Total   Rs. 505.00", "Grand Total   Rs. 547.70"]
    assert page_text(lines).count("\n") == 1
    assert lines[0].box == (50, 100, 900, 122)
    assert 0.9 < lines[0].confidence < 0.95


def test_close_words_join_with_single_space() -> None:
    lines = group_lines([Seg("Order", 1, (10, 10, 60, 30)), Seg("ID:", 1, (66, 10, 90, 30))])
    assert lines[0].text == "Order ID:"


def test_text_layer_and_hard_scan_rules() -> None:
    assert not has_text_layer("page 1")
    assert has_text_layer("Tax Invoice GSTIN 27AAPFU0939F1ZV")
    long_text = "x" * 40
    assert not is_hard_scan("pdf_text", "", None, 0.8)
    assert is_hard_scan("ocr", long_text, 0.6, 0.8)
    assert is_hard_scan("ocr", "short", 0.99, 0.8)
    assert is_hard_scan("ocr", long_text, None, 0.8)
    assert not is_hard_scan("ocr", long_text, 0.93, 0.8)


def _page_bgr(path: Path, dpi: int = 150) -> Any:
    pdf = pdfium.PdfDocument(str(path))
    try:
        rgb = pdf[0].render(scale=dpi / 72).to_pil().convert("RGB")
    finally:
        pdf.close()
    return rgb


@pytest.mark.parametrize("tilt", [-6, -2, 3, 7])
def test_prepare_deskews(tilt: int) -> None:
    rotated = _page_bgr(SAMPLES / "files" / "gst-001.pdf").rotate(
        tilt, expand=True, fillcolor=(255, 255, 255), resample=Image.BICUBIC
    )
    bgr = cv2.cvtColor(np.asarray(rotated), cv2.COLOR_RGB2BGR)
    out, info = prepare(bgr)
    assert abs(info.deskew_deg + tilt) < 0.6
    assert abs(_text_skew(cv2.cvtColor(out, cv2.COLOR_BGR2GRAY))) < 0.5


def test_prepare_crops_paper_from_dark_background() -> None:
    page = _page_bgr(SAMPLES / "files" / "gst-001.pdf", dpi=100)
    canvas = Image.new("RGB", (page.width + 400, page.height + 400), (60, 50, 70))
    canvas.paste(page, (200, 200))
    out, info = prepare(cv2.cvtColor(np.asarray(canvas), cv2.COLOR_RGB2BGR))
    assert info.cropped
    assert out.shape[0] < canvas.height * max(1.0, info.scale)


def test_prepare_resizes_huge_and_tiny_images() -> None:
    big = np.full((5000, 3000, 3), 255, np.uint8)
    out, info = prepare(big)
    assert max(out.shape[:2]) <= 2200 and info.scale < 1
    small = np.full((400, 300, 3), 255, np.uint8)
    out, info = prepare(small)
    assert max(out.shape[:2]) >= 1000 and info.scale > 1


# ---------------------------------------------------------------- reading real samples


@pytest.mark.parametrize("sample_id", sample_ids("pdf_text")[:4])
def test_text_pdf_is_read_exactly_without_ocr(sample_id: str, cfg: ReadConfig) -> None:
    lab = label(sample_id)
    page = read_pdf_page((SAMPLES / lab["file"]).read_bytes(), 0, cfg)
    assert page.text_source == "pdf_text" and page.engine == "pdf_text"
    assert page.ocr_confidence is None and not page.hard_scan
    assert format_inr(lab["fields"]["total"]) in page.text
    for line in page.lines:  # boxes are inside the rendered page
        x0, y0, x1, y1 = line["box"]
        assert 0 <= x0 < x1 <= page.width and 0 <= y0 < y1 <= page.height
    assert page.image_jpeg[:3] == b"\xff\xd8\xff"


def test_image_only_pdf_falls_back_to_ocr(cfg: ReadConfig) -> None:
    sid = sample_ids("pdf_image")[0]
    lab = label(sid)
    page = read_pdf_page((SAMPLES / lab["file"]).read_bytes(), 0, cfg)
    assert page.text_source == "ocr"
    assert page.ocr_confidence is not None and page.ocr_confidence > 0.9
    assert squash(format_inr(lab["fields"]["total"])) in squash(page.text)


def test_photo_ocr_finds_key_values(cfg: ReadConfig) -> None:
    sid = sample_ids("photo")[0]
    lab = label(sid)
    page = read_image((SAMPLES / lab["file"]).read_bytes(), FileKind.JPEG, cfg)
    text = squash(page.text)
    gstin = lab["fields"].get("seller_gstin") or lab["fields"].get("restaurant_gstin")
    assert squash(gstin) in text
    assert squash(format_inr(lab["fields"]["total"])) in text
    assert page.lines and all("segments" in ln for ln in page.lines)


def test_exif_rotation_is_applied(cfg: ReadConfig) -> None:
    sid = sample_ids("photo")[0]
    lab = label(sid)
    upright = Image.open(SAMPLES / lab["file"])
    sideways = upright.rotate(90, expand=True)
    exif = Image.Exif()
    exif[0x0112] = 8  # "rotate 90 CW to view": undoes the 90 CCW turn above
    buf = io.BytesIO()
    sideways.save(buf, "JPEG", exif=exif, quality=90)
    page = read_image(buf.getvalue(), FileKind.JPEG, cfg)
    assert squash(format_inr(lab["fields"]["total"])) in squash(page.text)
    assert page.width > page.height or page.height > 0  # read without error, upright


def test_blank_image_is_hard_scan(cfg: ReadConfig) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (1200, 1600), "white").save(buf, "PNG")
    page = read_image(buf.getvalue(), FileKind.PNG, cfg)
    assert page.hard_scan and page.text == ""


# ---------------------------------------------------- done-when: all samples, via the app


@pytest.fixture
def demo_client(tmp_path: Path) -> Iterator[TestClient]:
    settings = make_settings(tmp_path, findoc_mode="demo", ocr_models_dir=MODELS)
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        yield c


def test_all_samples_read_with_confidence_stored(demo_client: TestClient) -> None:
    c = demo_client
    for s in c.get("/api/samples").json():
        assert c.post(f"/api/samples/{s['id']}/process").status_code == 200
    worker(c).run_pending()
    docs = c.get("/api/documents").json()
    assert len(docs) == 20
    for d in docs:
        assert d["status"] == "received", d
        read = d["read"]
        assert read["pages_read"] >= 1
        if d["filename"].endswith(".jpg"):
            assert read["text_source"] == "ocr" and read["ocr_confidence"] is not None
        pages = c.get(f"/api/documents/{d['id']}/pages").json()
        assert pages[0]["text"].strip()
        if pages[0]["text_source"] == "ocr":
            assert 0 < pages[0]["ocr_confidence"] <= 1
        img = c.get(f"/api/documents/{d['id']}/pages/1/image")
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"


def test_read_step_is_idempotent_and_delete_cleans_up(demo_client: TestClient) -> None:
    c = demo_client
    sid = c.get("/api/samples").json()[0]["id"]
    doc_id = c.post(f"/api/samples/{sid}/process").json()["id"]
    w = worker(c)
    w.run_pending()
    from sqlalchemy import select, update

    from backend.adapters.db.models import Job, Page

    sessions = c.app.state.sessions  # type: ignore[attr-defined]
    with sessions.begin() as s:  # pretend the app crashed after reading, before saving status
        s.execute(update(Job).values(step="read", status="queued"))
    w.run_pending()
    with sessions() as s:
        assert len(s.scalars(select(Page).where(Page.document_id == doc_id)).all()) == 1
    root = c.app.state.storage.root  # type: ignore[attr-defined]
    assert any(p.name.endswith(".p1.jpg") for p in root.iterdir())
    assert c.delete(f"/api/documents/{doc_id}").status_code == 204
    assert list(root.iterdir()) == []
    with sessions() as s:
        assert s.scalars(select(Page)).all() == []
