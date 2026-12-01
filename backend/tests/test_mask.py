"""M4: masking, encrypted vault, log redaction. Done when: no phone, email or name
leaks in prompts (masked text) or logs."""

from __future__ import annotations

import logging
import os
import sqlite3
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.adapters import crypto
from backend.adapters.pii.presidio import get_detector
from backend.api.app import create_app
from backend.core.money import format_inr
from backend.core.pipeline import pii_patterns as P
from backend.core.pipeline.mask import Span, find_leaks, mask_pages, resolve_overlaps
from backend.core.schemas import FoodBill
from backend.logging_setup import configure_logging
from backend.tests.test_jobs import make_settings, worker
from backend.tests.test_read import MODELS
from backend.worker.read_task import ReadConfig, read_pdf_page
from evals.generator.build import GOLDEN_PLAN, build_dataset
from evals.generator.render import render_text_pdf


def squash(s: str) -> str:
    return "".join(s.split()).casefold()


# ---------------------------------------------------------------- patterns


@pytest.mark.parametrize(
    "text",
    [
        "+91 98765 43210",
        "9876543210",
        "098765-43210",
        "+919876543210",
        "987-654-3210",
        "0091 98765 43210",
    ],
)
def test_phone_numbers_found(text: str) -> None:
    assert P.PHONE.search(f"Call {text} now")
    assert P.PHONE.search(f"Contact: Riya, {text}, riya@example.com")  # comma right after
    assert P.PHONE.search(f"({text})")


@pytest.mark.parametrize("text", ["Phone+916443550927", "Mobile9876543210", "Tel:+91 98765 43210"])
def test_phone_glued_to_label_by_ocr(text: str) -> None:
    m = P.PHONE.search(text)
    assert m and m.group(0).replace(" ", "").endswith(("6443550927", "9876543210"))


@pytest.mark.parametrize(
    "text",
    [
        "Order #TG8802524207",  # order id
        "Order IDQB9399993457",  # order id glued to its label by OCR
        "Total 1,34,537.70",  # amount
        "GSTIN 27AAPFU0939F1ZV",
        "Invoice SPM/25-26/0124",
        "Bengaluru - 560099",  # PIN code
        "5,019.72",
        "Amount 98765 43210.50",  # decimals: an amount, not a phone
    ],
)
def test_phone_pattern_ignores_ids_and_amounts(text: str) -> None:
    assert not P.PHONE.search(text)


def test_pan_not_cut_out_of_gstin() -> None:
    assert P.PAN.search("PAN: AAPFU0939F")
    assert not P.PAN.search("GSTIN 27AAPFU0939F1ZV")


def test_aadhaar_and_card_need_valid_checksums() -> None:
    assert P.verhoeff_ok("234123412346")
    assert not P.verhoeff_ok("234123412345")
    assert P.luhn_ok("4111 1111 1111 1111")
    assert not P.luhn_ok("4111 1111 1111 1112")


def test_email_vs_upi() -> None:
    assert P.EMAIL.search("mail ishaan.das48@example.com")
    assert P.UPI.search("UPI ID: ananya366@okfakebank")
    assert not P.UPI.search("ishaan.das48@example.com")


def test_log_redaction_text() -> None:
    out = P.redact(
        "user +91 98765 43210 mail a.b@example.com upi riya1@okaxis card 4111111111111111"
    )
    assert (
        "98765" not in out
        and "example.com" not in out
        and "okaxis" not in out
        and "4111" not in out
    )
    assert "[PHONE]" in out and "[EMAIL]" in out and "[UPI]" in out and "[CARD]" in out
    assert (
        P.redact("total 1,34,537.70 order QB8802524207") == "total 1,34,537.70 order QB8802524207"
    )


# ---------------------------------------------------------------- mask logic


class FakeDetector:
    def __init__(self, spans: dict[str, list[Span]]) -> None:
        self.spans = spans

    def detect(self, text: str) -> list[Span]:
        return self.spans.get(text, [])


def test_overlaps_prefer_longer_span() -> None:
    spans = [Span("UPI", 0, 10), Span("EMAIL", 0, 20), Span("PHONE", 25, 30)]
    assert resolve_overlaps(spans) == [Span("EMAIL", 0, 20), Span("PHONE", 25, 30)]


def test_same_value_same_placeholder_across_pages_and_propagated() -> None:
    p1 = "Customer: Riya Shah, +91 98765 43210"
    p2 = "Thanks RIYA  SHAH. Call +91 98765 43210"
    det = FakeDetector({p1: [Span("NAME", 10, 19), Span("PHONE", 21, 36)], p2: []})
    res = mask_pages([p1, p2], det)
    assert res.pages[0] == "Customer: [NAME_1], [PHONE_1]"
    assert res.pages[1] == "Thanks [NAME_1]. Call [PHONE_1]"
    assert res.vault == {
        "[NAME_1]": ("NAME", "Riya Shah"),
        "[PHONE_1]": ("PHONE", "+91 98765 43210"),
    }


def test_find_leaks_is_the_last_guard() -> None:
    assert find_leaks("Customer [NAME_1] paid 500.00", ["Riya Shah"]) == []
    assert find_leaks("Customer Riya   Shah", ["Riya Shah"]) == ["Riya Shah"]
    assert find_leaks("ring 9876543210", []) == ["9876543210"]


# ---------------------------------------------------------------- real detector on bills


def test_presidio_keeps_business_details() -> None:
    det = get_detector()
    text = (
        "Sold by: Wok Hub, GSTIN 24LFOFW2449M1ZZ\n"
        "2 x Paneer Butter Masala   560.00\n"
        "Laxmi Weavers Depot & Co.\n"
        "Invoice # SPM/26-27/0157   Invoice Date: 12 Aug 2026\n"
        "Order #TG8802524207\n"
        "Grand Total   Rs. 1,34,537.70"
    )
    res = mask_pages([text], det)
    assert res.pages[0] == text  # nothing personal here: nothing masked


def test_presidio_masks_customer_block() -> None:
    text = (
        "Customer: Ishaan Das | +91 86507 80475 | ishaan.das48@example.com\n"
        "Delivery address: 386, Flat 30D, Salt Lake Sector V, Ahmedabad - 380080\n"
        "Attn: Nikhil Gill (nikhil.gill98@example.com, +91 95204 34200)\n"
        "UPI ID: ananya366@okfakebank   PAN AAPFU0939F   Aadhaar 2341 2341 2346"
    )
    res = mask_pages([text], get_detector())
    masked = res.pages[0]
    for value in ["Ishaan Das", "86507", "ishaan.das48", "Salt Lake", "380080", "Nikhil Gill",
                  "95204", "ananya366", "AAPFU0939F", "2341 2341 2346"]:  # fmt: skip
        assert value not in masked, value
    kinds = {k for k, _ in res.vault.values()}
    assert {"NAME", "PHONE", "EMAIL", "ADDRESS", "UPI", "PAN", "AADHAAR"} <= kinds


@pytest.fixture(scope="module")
def cfg() -> ReadConfig:
    return ReadConfig(dpi=200, models_dir=MODELS, hard_scan_confidence=0.8)


def test_golden_text_bills_no_leaks_and_business_fields_kept(cfg: ReadConfig) -> None:
    """Done-when on 300 golden bills (text layer): every phone, email, name, address and
    UPI handle on the bill is masked; vendor, GSTIN, total and order/invoice no survive."""
    det = get_detector()
    leaks, lost = [], []
    for doc in build_dataset(GOLDEN_PLAN, 20251122):
        page = read_pdf_page(render_text_pdf(doc), 0, cfg)
        masked = mask_pages([page.text], det).pages[0]
        sq = squash(masked)
        for kind, value in doc.pii.items():
            if squash(value) in sq:
                leaks.append((doc.id, kind, value))
        b = doc.bill
        if isinstance(b, FoodBill):
            keep = [b.restaurant_name, b.restaurant_gstin, b.order_id, format_inr(b.total)]
        else:
            keep = [b.seller_name, b.seller_gstin, b.invoice_no, format_inr(b.total)]
        lost += [(doc.id, v) for v in keep if v and squash(v) not in sq]
    assert leaks == []
    assert len(lost) <= 3, lost[:10]  # business names are kept almost always


# ---------------------------------------------------------------- app: vault, encryption, logs


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    settings = make_settings(tmp_path, findoc_mode="demo", ocr_models_dir=MODELS)
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        yield c


def test_samples_masked_vault_encrypted_and_db_has_no_plain_pii(
    client: TestClient, tmp_path: Path
) -> None:
    import json

    from backend.tests.test_read import SAMPLES

    c = client
    for s in c.get("/api/samples").json():
        c.post(f"/api/samples/{s['id']}/process")
    worker(c).run_pending()
    pii_values: list[str] = []
    for d in c.get("/api/documents").json():
        assert d["status"] == "received", d
        label = json.loads(
            (SAMPLES / "labels" / d["filename"].rsplit(".", 1)[0]).with_suffix(".json").read_text()
        )
        pii_values += label["pii"].values()
        for page in c.get(f"/api/documents/{d['id']}/pages").json():
            masked = page["masked_text"]
            assert masked and "[" in masked
            assert find_leaks(masked, label["pii"].values()) == [], d["filename"]

    # The database file itself must not contain any personal value in clear.
    db = tmp_path / "data" / "findoc.db"
    con = sqlite3.connect(db)
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert all(v.startswith("enc1:") for (v,) in con.execute("SELECT value FROM pii_vault"))
    assert all(t.startswith("enc1:") for (t,) in con.execute("SELECT text FROM pages"))
    assert con.execute("SELECT count(*) FROM pii_vault").fetchone()[0] > 20
    con.close()
    raw = db.read_bytes() + (
        db.with_suffix(".db-wal").read_bytes() if db.with_suffix(".db-wal").exists() else b""
    )
    for value in pii_values:
        assert value.encode() not in raw, value

    key = tmp_path / "data" / "vault.key"
    assert stat.S_IMODE(os.stat(key).st_mode) == 0o600


def test_cipher_roundtrip_and_tamper_detection() -> None:
    cipher = crypto.Cipher(b"k" * 32)
    token = cipher.encrypt("Riya Shah")
    assert token.startswith("enc1:") and "Riya" not in token
    assert cipher.decrypt(token) == "Riya Shah"
    assert cipher.encrypt("Riya Shah") != token  # fresh nonce each time
    tampered = token[:-4] + ("AAAA" if token[-4:] != "AAAA" else "BBBB")
    with pytest.raises(Exception):  # noqa: B017 - InvalidTag
        cipher.decrypt(tampered)
    with pytest.raises(Exception):  # noqa: B017
        crypto.Cipher(b"x" * 32).decrypt(token)


def test_logs_are_redacted(tmp_path: Path) -> None:
    configure_logging(tmp_path / "logs")
    log = logging.getLogger("findoc.test")
    log.info("customer phone %s email %s", "+91 98765 43210", "riya.shah@example.com")
    try:
        raise ValueError("bad value 9876543210 for upi riya1@okaxis")
    except ValueError:
        log.exception("step failed")
    for h in logging.getLogger().handlers:
        h.flush()
    text = (tmp_path / "logs" / "findoc.log").read_text()
    assert "98765" not in text and "riya.shah@example.com" not in text and "okaxis" not in text
    assert "[PHONE]" in text and "[EMAIL]" in text and "ValueError" in text
    root = logging.getLogger()
    for h in [h for h in root.handlers if getattr(h, "_findoc", False)]:
        root.removeHandler(h)
        h.close()


@pytest.mark.parametrize(
    "text, name",
    [
        (
            "Dolivered to:Deepa Fernandes\n105, Park Street",
            "Deepa Fernandes",
        ),  # golden food-118 photo
        ("Deliveredto: Ravi Kumar", "Ravi Kumar"),
        ("Cust0mer: Asha Rao", "Asha Rao"),
        ("Rec1pient - Meena Iyer", "Meena Iyer"),
    ],
)
def test_ocr_misread_labels_still_hide_names(text: str, name: str) -> None:
    masked = mask_pages([text], get_detector())
    assert name not in masked.pages[0]
    for word in name.split():
        assert word not in masked.pages[0]


def test_ocr_tolerant_labels_leave_ordinary_words() -> None:
    masked = mask_pages(["Shipping to Bangalore\nDelivery charges 48.00"], get_detector())
    assert "Bangalore" in masked.pages[0]
    assert "48.00" in masked.pages[0]
