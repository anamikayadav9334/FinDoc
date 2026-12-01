"""Excel workbook and PDF summary from report data (plain dicts, money in paise).

No AI: every number comes from confirmed bills via SQL. Pure: returns bytes; fonts are
passed in as bytes by the caller.
"""

from __future__ import annotations

import io
from typing import Any

from backend.core.money import format_inr

DISCLAIMER = "FinDoc is a checking tool, not tax advice. Confirm anything important with your CA."
INR_FMT = '"₹"#,##0.00'

# (sheet title, key in data, [(column header, key, is_money)])
SHEETS: list[tuple[str, str, list[tuple[str, str, bool]]]] = [
    ("Monthly summary", "monthly", [
        ("Month", "month", False), ("Bills", "bills", False), ("Spent", "spent", True),
        ("Food / items", "subtotal", True), ("Fees", "fees", True), ("Tax", "tax", True),
        ("Discounts", "discount", True), ("Change vs previous month", "change", False),
    ]),
    ("Fees by platform", "fees_by_platform", [
        ("Platform", "platform", False), ("Orders", "orders", False),
        ("Delivery fee", "delivery", True), ("GST on delivery", "delivery_gst", True),
        ("Platform fee", "platform_fee", True), ("GST on platform fee", "platform_gst", True),
        ("Packaging", "packaging", True), ("Surge, rain & other", "extra", True), ("Total fees", "total", True),
    ]),
    ("GST by month", "gst_by_month", [
        ("Month", "month", False), ("Taxable value", "taxable", True), ("CGST", "cgst", True),
        ("SGST", "sgst", True), ("IGST", "igst", True), ("Total GST", "gst", True),
    ]),
    ("GST by vendor", "gst_by_vendor", [
        ("Vendor", "vendor", False), ("GSTIN", "gstin", False), ("Bills", "bills", False),
        ("Taxable value", "taxable", True), ("CGST", "cgst", True), ("SGST", "sgst", True),
        ("IGST", "igst", True), ("Total GST", "gst", True),
    ]),
    ("GST problems", "gst_problems", [
        ("Date", "bill_date", False), ("Vendor", "vendor", False), ("Bill no.", "bill_no", False),
        ("Check", "rule_id", False), ("Status", "status", False), ("What to ask the vendor", "message", False),
    ]),
    ("Top vendors", "vendors", [
        ("Vendor", "vendor", False), ("Type", "doc_type", False), ("Bills", "bills", False),
        ("Total spent", "total", True), ("Average bill", "avg", True), ("GST", "tax", True),
    ]),
    ("Issues", "issues", [
        ("Date", "bill_date", False), ("Vendor", "vendor", False), ("Bill no.", "bill_no", False),
        ("Check", "rule_id", False), ("Result", "result", False), ("Status", "status", False),
        ("Details", "message", False),
    ]),
    ("Bills", "bills", [
        ("Date", "bill_date", False), ("Type", "doc_type", False), ("Vendor", "vendor", False),
        ("Platform", "platform", False), ("Bill no.", "bill_no", False), ("GSTIN", "gstin", False),
        ("Subtotal", "subtotal", True), ("Fees", "fees", True), ("Tax", "tax", True),
        ("Discount", "discount", True), ("Total", "total", True), ("Open problems", "open_problems", False),
    ]),
]  # fmt: skip


def _change(v: Any) -> str:
    return "" if v is None else f"{v:+.1f}%"


def excel(data: dict[str, Any]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    header_fill = PatternFill("solid", fgColor="F0FDFA")
    for title, key, cols in SHEETS:
        ws = wb.create_sheet(title)
        ws.append([f"FinDoc · {title}", f"{data['period']['label']}"])
        ws["A1"].font = Font(bold=True, size=13)
        ws.append([DISCLAIMER])
        ws["A2"].font = Font(italic=True, color="475569")
        ws.append([])
        ws.append([c[0] for c in cols])
        for i in range(1, len(cols) + 1):
            cell = ws.cell(row=4, column=i)
            cell.font = Font(bold=True)
            cell.fill = header_fill
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        for row in data.get(key, []):
            values = []
            for _, field, money in cols:
                v = row.get(field)
                if money:
                    values.append(None if v is None else round(v / 100, 2))
                elif field == "change":
                    values.append(_change(v))
                else:
                    values.append(v)
            ws.append(values)
        for i, (_, _, money) in enumerate(cols, start=1):
            letter = get_column_letter(i)
            if money:
                for cell in ws[letter][4:]:
                    cell.number_format = INR_FMT
            longest = max([len(str(c.value or "")) for c in ws[letter][3:]] + [10])
            ws.column_dimensions[letter].width = min(60, longest + 2)
        ws.freeze_panes = "A5"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def pdf(data: dict[str, Any], regular_font: bytes, bold_font: bytes) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    for name, blob in (("Inter", regular_font), ("Inter-Bold", bold_font)):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, io.BytesIO(blob)))
    accent, border, muted = (
        colors.HexColor("#0F766E"),
        colors.HexColor("#E2E8F0"),
        colors.HexColor("#475569"),
    )
    h1 = ParagraphStyle(
        "h1", fontName="Inter-Bold", fontSize=20, leading=26, textColor=colors.HexColor("#0F172A")
    )
    h2 = ParagraphStyle(
        "h2", fontName="Inter-Bold", fontSize=13, leading=18, spaceBefore=10, spaceAfter=6
    )
    body = ParagraphStyle("body", fontName="Inter", fontSize=9.5, leading=13)
    small = ParagraphStyle("small", fontName="Inter", fontSize=8, leading=11, textColor=muted)

    def rs(p: int | None) -> str:
        return "—" if p is None else format_inr(p, "₹")

    def table(header: list[str], rows: list[list[str]], widths: list[float]) -> Table:
        t = Table([header, *rows] if rows else [header, ["No data for this period."] + [""] * (len(header) - 1)],
                  colWidths=[w * mm for w in widths], repeatRows=1)  # fmt: skip
        t.setStyle(TableStyle([
            ("FONT", (0, 0), (-1, -1), "Inter", 8.5),
            ("FONT", (0, 0), (-1, 0), "Inter-Bold", 8.5),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F0FDFA")),
            ("LINEBELOW", (0, 0), (-1, -1), 0.4, border),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))  # fmt: skip
        return t

    t = data["totals"]
    story: list[Any] = [
        Paragraph("FinDoc summary", h1),
        Paragraph(f"{data['period']['label']} · confirmed bills only", small),
        Spacer(1, 8),
    ]
    kpis = Table(
        [["Total spent", "Bills", "Fees paid", "GST paid", "Possible overcharges"],
         [rs(t["spent"]), str(t["bills"]), rs(t["fees"]), rs(t["tax"]), rs(t["overcharge"])]],
        colWidths=[34 * mm] * 5,
    )  # fmt: skip
    kpis.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, 0), "Inter", 8), ("TEXTCOLOR", (0, 0), (-1, 0), muted),
        ("FONT", (0, 1), (-1, 1), "Inter-Bold", 13), ("TEXTCOLOR", (4, 1), (4, 1), colors.HexColor("#9A3412")),
        ("BOX", (0, 0), (-1, -1), 0.5, border), ("INNERGRID", (0, 0), (-1, -1), 0.5, border),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))  # fmt: skip
    story += [kpis, Paragraph("Month by month", h2)]
    story.append(table(
        ["Month", "Bills", "Spent", "Fees", "Tax", "Change"],
        [[m["month"], str(m["bills"]), rs(m["spent"]), rs(m["fees"]), rs(m["tax"]), _change(m["change"])] for m in data["monthly"]],
        [30, 18, 34, 30, 30, 26],
    ))  # fmt: skip
    story += [Paragraph("Where the fees went (food delivery)", h2)]
    story.append(table(
        ["Platform", "Orders", "Delivery + GST", "Platform + GST", "Packaging", "Other", "Total"],
        [[f["platform"] or "—", str(f["orders"]), rs(f["delivery"] + f["delivery_gst"]),
          rs(f["platform_fee"] + f["platform_gst"]), rs(f["packaging"]), rs(f["extra"]), rs(f["total"])]
         for f in data["fees_by_platform"]],
        [28, 16, 28, 28, 24, 22, 26],
    ))  # fmt: skip
    story += [Paragraph("GST by vendor", h2)]
    story.append(table(
        ["Vendor", "Bills", "Taxable", "CGST", "SGST", "IGST", "GST"],
        [[Paragraph(g["vendor"], body), str(g["bills"]), rs(g["taxable"]), rs(g["cgst"]), rs(g["sgst"]), rs(g["igst"]), rs(g["gst"])]
         for g in data["gst_by_vendor"]],
        [48, 14, 26, 22, 22, 22, 24],
    ))  # fmt: skip
    if data["gst_problems"]:
        story += [Paragraph("Bills with GST problems (ask the vendor to fix)", h2)]
        story.append(table(
            ["Date", "Vendor", "Bill no.", "Problem"],
            [[p["bill_date"], Paragraph(p["vendor"], body), p["bill_no"] or "—", Paragraph(p["message"], body)]
             for p in data["gst_problems"]],
            [22, 40, 30, 86],
        ))  # fmt: skip
    story += [Paragraph("Top vendors", h2)]
    story.append(table(
        ["Vendor", "Bills", "Total", "Average"],
        [[Paragraph(v["vendor"], body), str(v["bills"]), rs(v["total"]), rs(v["avg"])] for v in data["vendors"][:10]],
        [90, 20, 34, 34],
    ))  # fmt: skip
    story += [Spacer(1, 14), Paragraph(DISCLAIMER, small)]

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm, title="FinDoc summary",
                            author="FinDoc")  # fmt: skip
    _ = accent
    doc.build(story)
    return buf.getvalue()
