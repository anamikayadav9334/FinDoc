"""Reports from confirmed bills only, with plain SQL over the read-only views (no AI)."""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.adapters.db.models import Bill, Document
from backend.core.bills import money_value
from backend.core.reports.build import excel, pdf
from backend.worker.pipeline import document_file_key

router = APIRouter(prefix="/api/reports")

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
GST_RULES = (
    "tax_split",
    "tax_math",
    "gstin_format",
    "food_gst",
    "delivery_fee_gst",
    "platform_fee_gst",
    "line_math",
)


def _range(month: str, from_: str, to: str) -> tuple[str, str, str]:
    """(start, end, label) as ISO dates; default: all time."""
    if month:
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise HTTPException(422, "month must look like 2026-11")
        y, m = map(int, month.split("-"))
        if not 1 <= m <= 12:
            raise HTTPException(422, "month must be between 01 and 12")
        import calendar

        last = calendar.monthrange(y, m)[1]
        return f"{month}-01", f"{month}-{last:02d}", date(y, m, 1).strftime("%B %Y")
    try:
        start = date.fromisoformat(from_) if from_ else date(2000, 1, 1)
        end = date.fromisoformat(to) if to else date(2999, 12, 31)
    except ValueError as exc:
        raise HTTPException(422, "dates must look like 2026-11-30") from exc
    label = "All confirmed bills" if not (from_ or to) else f"{start:%d %b %Y} to {end:%d %b %Y}"
    return start.isoformat(), end.isoformat(), label


def _rows(s: Session, sql: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(r._mapping) for r in s.execute(text(sql), params)]


def report_data(s: Session, start: str, end: str, label: str) -> dict[str, Any]:
    p = {"start": start, "end": end}
    where = "bill_date BETWEEN :start AND :end"
    monthly = _rows(s, f"""
        SELECT bill_month AS month, COUNT(*) AS bills, SUM(total_paise) AS spent,
               SUM(subtotal_paise) AS subtotal, SUM(fees_paise) AS fees, SUM(tax_paise) AS tax,
               SUM(discount_paise) AS discount
        FROM v_bills WHERE {where} GROUP BY bill_month ORDER BY bill_month""", **p)  # fmt: skip
    prev = None
    for m in monthly:
        m["change"] = None if not prev else round((m["spent"] - prev) * 100 / prev, 1)
        prev = m["spent"]
    fees = _rows(s, f"""
        SELECT COALESCE(platform, '') AS platform, COUNT(*) AS orders,
               SUM(delivery_fee_paise) AS delivery, SUM(delivery_fee_gst_paise) AS delivery_gst,
               SUM(platform_fee_paise) AS platform_fee, SUM(platform_fee_gst_paise) AS platform_gst,
               SUM(packaging_paise) AS packaging, SUM(extra_charges_paise) AS extra,
               SUM(delivery_fee_paise + delivery_fee_gst_paise + platform_fee_paise
                   + platform_fee_gst_paise + packaging_paise + extra_charges_paise) AS total
        FROM v_fees WHERE {where} GROUP BY platform ORDER BY total DESC""", **p)  # fmt: skip
    gst_month = _rows(s, f"""
        SELECT bill_month AS month, SUM(taxable_paise) AS taxable, SUM(cgst_paise) AS cgst,
               SUM(sgst_paise) AS sgst, SUM(igst_paise) AS igst, SUM(cgst_paise + sgst_paise + igst_paise) AS gst
        FROM v_tax WHERE doc_type = 'gst_invoice' AND {where} GROUP BY bill_month ORDER BY bill_month""", **p)  # fmt: skip
    gst_vendor = _rows(s, f"""
        SELECT vendor, MAX(gstin) AS gstin, COUNT(*) AS bills, SUM(taxable_paise) AS taxable,
               SUM(cgst_paise) AS cgst, SUM(sgst_paise) AS sgst, SUM(igst_paise) AS igst,
               SUM(cgst_paise + sgst_paise + igst_paise) AS gst
        FROM v_tax WHERE doc_type = 'gst_invoice' AND {where} GROUP BY vendor ORDER BY gst DESC""", **p)  # fmt: skip
    issues = _rows(s, f"""
        SELECT bill_id, bill_date, vendor, bill_no, rule_id, result, status, message
        FROM v_issues WHERE {where} ORDER BY bill_date DESC, vendor""", **p)  # fmt: skip
    vendors = _rows(s, f"""
        SELECT vendor, doc_type, COUNT(*) AS bills, SUM(total_paise) AS total,
               CAST(ROUND(AVG(total_paise)) AS INTEGER) AS avg, SUM(tax_paise) AS tax
        FROM v_bills WHERE {where} GROUP BY vendor, doc_type ORDER BY total DESC""", **p)  # fmt: skip
    bills = _rows(s, f"""
        SELECT bill_id, bill_date, doc_type, vendor, platform, bill_no, gstin,
               subtotal_paise AS subtotal, fees_paise AS fees, tax_paise AS tax,
               discount_paise AS discount, total_paise AS total, open_problems
        FROM v_bills WHERE {where} ORDER BY bill_date""", **p)  # fmt: skip
    overcharge = 0
    for i in issues:
        if i["result"] == "fail" and i["status"] == "open":
            row = s.execute(
                text("SELECT c.expected, c.actual FROM checks c JOIN bills b ON b.document_id = c.document_id "
                     "WHERE b.id = :bid AND c.rule_id = :rid"), {"bid": i["bill_id"], "rid": i["rule_id"]},
            ).first()  # fmt: skip
            if row:
                exp_, act = money_value(row[0] or ""), money_value(row[1] or "")
                if exp_ is not None and act is not None and act > exp_:
                    overcharge += act - exp_
    return {
        "period": {"start": start, "end": end, "label": label},
        "totals": {
            "bills": len(bills),
            "spent": sum(b["total"] for b in bills),
            "fees": sum(b["fees"] for b in bills),
            "tax": sum(b["tax"] for b in bills),
            "overcharge": overcharge,
        },
        "monthly": monthly,
        "fees_by_platform": fees,
        "gst_by_month": gst_month,
        "gst_by_vendor": gst_vendor,
        "gst_problems": [i for i in issues if i["rule_id"] in GST_RULES and i["result"] == "fail"],
        "vendors": vendors,
        "issues": issues,
        "bills": bills,
        "months_available": [
            r["m"] for r in _rows(s, "SELECT DISTINCT bill_month AS m FROM v_bills ORDER BY m DESC")
        ],
    }


def _data(request: Request, month: str, from_: str, to: str) -> dict[str, Any]:
    start, end, label = _range(month, from_, to)
    with request.app.state.sessions() as s:
        return report_data(s, start, end, label)


def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "report"


@router.get("")
def reports(request: Request, month: str = "", from_: str = "", to: str = "") -> dict[str, Any]:
    return _data(request, month, from_, to)


@router.get("/export.xlsx")
def export_xlsx(request: Request, month: str = "", from_: str = "", to: str = "") -> Response:
    data = _data(request, month, from_, to)
    return Response(
        excel(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="findoc-{_slug(data["period"]["label"])}.xlsx"'
        },
    )


@router.get("/summary.pdf")
def summary_pdf(request: Request, month: str = "", from_: str = "", to: str = "") -> Response:
    data = _data(request, month, from_, to)
    blob = pdf(
        data, (FONTS / "Inter-Regular.ttf").read_bytes(), (FONTS / "Inter-Bold.ttf").read_bytes()
    )
    return Response(
        blob, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="findoc-{_slug(data["period"]["label"])}.pdf"'},
    )  # fmt: skip


@router.get("/ca-pack.zip")
def ca_pack(request: Request, month: str = "", from_: str = "", to: str = "") -> Response:
    """Excel workbook + the original bill files, zipped for your CA."""
    data = _data(request, month, from_, to)
    storage = request.app.state.storage
    buf = io.BytesIO()
    missing = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("findoc-report.xlsx", excel(data))
        with request.app.state.sessions() as s:
            for row in data["bills"]:
                bill = s.get(Bill, row["bill_id"])
                doc = s.get(Document, bill.document_id) if bill else None
                if doc is None:
                    continue
                key = document_file_key(doc)
                ext = key.rsplit(".", 1)[-1]
                stem = f"{row['bill_date']}_{_slug(row['vendor'])[:40]}_{_slug(row['bill_no'] or '')[:30]}"
                name = f"originals/{stem}_bill{row['bill_id']}.{ext}"  # bill id keeps names unique
                if storage.exists(key):
                    z.writestr(name, storage.get(key))
                else:
                    missing.append(
                        f"{row['bill_date']} {row['vendor']} {row['bill_no'] or ''}".strip()
                    )
        notes = [
            "FinDoc CA pack",
            f"Period: {data['period']['label']}",
            f"Confirmed bills: {data['totals']['bills']}",
            "",
            "findoc-report.xlsx has one sheet per report plus every bill.",
            "originals/ has the bill files as uploaded.",
        ]
        if missing:
            notes += [
                "",
                "Originals no longer stored (auto-deleted after the retention period):",
                *missing,
            ]
        notes += ["", "FinDoc is a checking tool, not tax advice."]
        z.writestr("README.txt", "\n".join(notes) + "\n")
        z.writestr("summary.json", json.dumps(data["totals"], indent=2))
    return Response(
        buf.getvalue(), media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="findoc-ca-pack-{_slug(data["period"]["label"])}.zip"'},
    )  # fmt: skip
