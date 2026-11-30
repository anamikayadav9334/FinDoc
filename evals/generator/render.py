"""Render synthetic bills: PDF with text layer, image-only PDF, or phone-style photo.

PDFs use ReportLab with `invariant=1` so the same seed always gives identical bytes.
Built-in PDF fonts can't draw the rupee sign, so layouts print "Rs." or "INR" (as many
real bills do).
"""

from __future__ import annotations

import io
import random
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageEnhance, ImageFilter
from reportlab import rl_config
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from backend.core.gstin import STATE_CODES, state_code_of
from backend.core.money import format_inr
from backend.core.schemas import FoodBill, GstInvoice
from evals.generator.build import HOME_STATE, Doc

rl_config.invariant = 1

PAGE_W, PAGE_H = A4
MARGIN = 48


class Page:
    """Tiny top-down text layout helper on a ReportLab canvas."""

    def __init__(self, canvas: Canvas, font: str = "Helvetica", size: float = 10) -> None:
        self.c = canvas
        self.font, self.bold = font, {"Helvetica": "Helvetica-Bold", "Times-Roman": "Times-Bold",
                                       "Courier": "Courier-Bold"}[font]  # fmt: skip
        self.size = size
        self.y = PAGE_H - MARGIN
        self.left, self.right = MARGIN, PAGE_W - MARGIN

    def _line_h(self, size: float) -> float:
        return size * 1.45

    def text(self, s: str, size: float | None = None, bold: bool = False, center: bool = False,
             x: float | None = None) -> None:  # fmt: skip
        size = size or self.size
        self.c.setFont(self.bold if bold else self.font, size)
        if center:
            self.c.drawCentredString(PAGE_W / 2, self.y, s)
        else:
            self.c.drawString(x if x is not None else self.left, self.y, s)
        self.y -= self._line_h(size)

    def kv(self, label: str, value: str, bold: bool = False, size: float | None = None) -> None:
        size = size or self.size
        self.c.setFont(self.bold if bold else self.font, size)
        self.c.drawString(self.left, self.y, label)
        self.c.drawRightString(self.right, self.y, value)
        self.y -= self._line_h(size)

    def hr(self, gap: float = 6) -> None:
        self.y += 4
        self.c.setLineWidth(0.6)
        self.c.line(self.left, self.y, self.right, self.y)
        self.y -= gap + 6

    def space(self, h: float = 8) -> None:
        self.y -= h

    def table(self, headers: list[str], rows: list[list[str]], widths: list[float],
              align: str, size: float | None = None) -> None:  # fmt: skip
        """`widths` are fractions of the usable width; `align` is 'l'/'r' per column."""
        size = size or self.size
        usable = self.right - self.left
        xs, x = [], self.left
        for w in widths:
            xs.append((x, x + w * usable))
            x += w * usable

        def row(cells: list[str], bold: bool) -> None:
            self.c.setFont(self.bold if bold else self.font, size)
            for (x0, x1), cell, a in zip(xs, cells, align, strict=True):
                if a == "r":
                    self.c.drawRightString(x1 - 4, self.y, cell)
                else:
                    self.c.drawString(x0, self.y, cell)
            self.y -= self._line_h(size)

        row(headers, True)
        self.hr(2)
        for r in rows:
            row(r, False)
        self.hr(2)


def _qty(q: Decimal) -> str:
    return f"{q.normalize():f}" if q != q.to_integral_value() else str(int(q))


def _rate(r: Decimal | None) -> str:
    return "" if r is None else f"{r.normalize():f}%"


def _d(d: date, style: str) -> str:
    return {"long": d.strftime("%d %b %Y"), "slash": d.strftime("%d/%m/%Y"),
            "dash": d.strftime("%d-%m-%Y")}[style]  # fmt: skip


# --------------------------------------------------------------------------- food layouts


def _food_quickbite(p: Page, b: FoodBill, ctx: dict[str, Any]) -> None:
    def m(v: int) -> str:
        return f"Rs. {format_inr(v)}"

    cust = ctx["customer"]
    p.text("QuickBite", size=22, bold=True)
    p.text("Order Summary and Tax Invoice", size=11)
    p.space()
    p.text(f"Order ID: {b.order_id}")
    p.text(f"Order placed: {_d(b.bill_date, 'long')}, {ctx['order_time']}")
    p.space()
    p.text(b.restaurant_name, bold=True)
    p.text(ctx["restaurant_address"], size=9)
    if b.restaurant_gstin:
        p.text(f"GSTIN: {b.restaurant_gstin}", size=9)
    p.space()
    p.text(f"Delivered to: {cust['name']}", bold=True)
    p.text(cust["address"], size=9)
    p.text(f"Phone: {cust['phone']}", size=9)
    p.space()
    p.table(["Item", "Qty", "Price", "Amount"],
            [[i.description, _qty(i.quantity), format_inr(i.unit_price or 0), format_inr(i.amount)]
             for i in b.items], [0.55, 0.1, 0.17, 0.18], "lrrr")  # fmt: skip
    p.kv("Item Total", m(b.item_total))
    if b.packaging_fee:
        p.kv("Packaging charges", m(b.packaging_fee))
    if b.delivery_fee:
        p.kv("Delivery partner fee", m(b.delivery_fee))
    if b.delivery_fee_gst:
        p.kv("GST on delivery fee (18%)", m(b.delivery_fee_gst))
    _platform_rows(p, b, m)
    for e in b.extra_charges:
        p.kv(e.label, m(e.amount))
    half = _rate(b.food_gst_rate / 2)
    p.kv(f"CGST ({half})", m(b.food_gst // 2))
    p.kv(f"SGST ({half})", m(b.food_gst - b.food_gst // 2))
    if b.discount:
        p.kv(f"Coupon discount ({b.coupon_code})", f"- {m(b.discount)}")
    p.hr()
    p.kv("Grand Total", m(b.total), bold=True, size=13)
    p.space()
    pay = ctx["payment"]
    p.text(f"Paid via UPI ({cust['upi']})" if pay == "UPI" else f"Payment: {pay}", size=9)
    p.space(20)
    p.text("This is a computer generated invoice and does not need a signature.", size=8)


def _platform_rows(p: Page, b: FoodBill, m: Any) -> None:
    if b.platform_fee_inclusive:
        p.kv("Platform fee (incl. GST)", m(b.platform_fee))
    else:
        p.kv("Platform fee", m(b.platform_fee))
    if b.platform_fee_gst:
        p.kv("GST on platform fee (18%)", m(b.platform_fee_gst))


def _food_tastygo(p: Page, b: FoodBill, ctx: dict[str, Any]) -> None:
    def m(v: int) -> str:
        return f"INR {format_inr(v)}"

    cust = ctx["customer"]
    p.text("TastyGo", size=20, bold=True, center=True)
    p.text("Your order summary & bill", center=True)
    p.space()
    p.kv(f"Order #{b.order_id}", f"{_d(b.bill_date, 'slash')} {ctx['order_time']}")
    p.text(f"Customer: {cust['name']} | {cust['phone']} | {cust['email']}", size=9)
    p.text(f"Delivery address: {cust['address']}", size=9)
    p.space()
    gst = f", GSTIN {b.restaurant_gstin}" if b.restaurant_gstin else ""
    p.text(f"Sold by: {b.restaurant_name}{gst}", size=9)
    p.space()
    p.table(["Qty x Item", "Amount"],
            [[f"{_qty(i.quantity)} x {i.description}", format_inr(i.amount)] for i in b.items],
            [0.75, 0.25], "lr")  # fmt: skip
    p.kv("Subtotal", m(b.item_total))
    if b.packaging_fee:
        p.kv("Restaurant packaging", m(b.packaging_fee))
    p.kv(f"Taxes (GST {_rate(b.food_gst_rate)} on food)", m(b.food_gst))
    if b.delivery_fee:
        p.kv("Delivery charges", m(b.delivery_fee))
    if b.delivery_fee_gst:
        p.kv("GST on delivery (18%)", m(b.delivery_fee_gst))
    _platform_rows(p, b, m)
    for e in b.extra_charges:
        p.kv(e.label, m(e.amount))
    if b.discount:
        p.kv(f"Discount ({b.coupon_code})", f"-{m(b.discount)}")
    p.hr()
    p.kv("Total paid", m(b.total), bold=True, size=13)
    p.text(f"Payment mode: {ctx['payment']}", size=9)
    if ctx["payment"] == "UPI":
        p.text(f"UPI ID: {cust['upi']}", size=9)


# --------------------------------------------------------------------------- GST layouts


def _tax_rows(p: Page, inv: GstInvoice, ctx: dict[str, Any], with_rates: bool, m: Any) -> None:
    for g in ctx["tax_groups"]:
        half, full = _rate(g["rate"] / 2), _rate(g["rate"])
        if g["igst"]:
            p.kv(f"IGST @ {full}" if with_rates else "IGST", m(g["igst"]))
        else:
            p.kv(f"CGST @ {half}" if with_rates else "CGST", m(g["cgst"]))
            p.kv(f"SGST @ {half}" if with_rates else "SGST", m(g["sgst"]))


def _place_of_supply(inv: GstInvoice) -> str:
    code = state_code_of(inv.buyer_gstin) or HOME_STATE
    return f"{STATE_CODES[code]} ({code})"


def _gst_classic(p: Page, inv: GstInvoice, ctx: dict[str, Any]) -> None:
    def m(v: int) -> str:
        return format_inr(v)

    c = ctx["contact"]
    p.text("TAX INVOICE", size=16, bold=True, center=True)
    p.space()
    p.text(inv.seller_name, size=13, bold=True)
    p.text(ctx["seller_address"], size=9)
    if inv.seller_gstin:
        p.text(f"GSTIN: {inv.seller_gstin}", size=9)
    p.space()
    if inv.invoice_no:
        p.kv("Invoice No.", inv.invoice_no)
    p.kv("Invoice Date", _d(inv.invoice_date, "dash"))
    p.kv("Place of Supply", _place_of_supply(inv))
    p.space()
    p.text("Bill To:", bold=True)
    p.text(inv.buyer_name)
    p.text(ctx["buyer_address"], size=9)
    if inv.buyer_gstin:
        p.text(f"GSTIN: {inv.buyer_gstin}", size=9)
    p.text(f"Contact: {c['name']}, {c['phone']}, {c['email']}", size=9)
    p.space()
    rows = [[str(n), ln.description, ln.hsn or "", _qty(ln.quantity), m(ln.unit_price or 0),
             m(ln.amount), _rate(ln.gst_rate)] for n, ln in enumerate(inv.lines, 1)]  # fmt: skip
    p.table(["Sr", "Description", "HSN/SAC", "Qty", "Rate", "Amount", "GST"], rows,
            [0.05, 0.4, 0.1, 0.08, 0.13, 0.15, 0.09], "lllrrrr", size=8.5)  # fmt: skip
    p.kv("Taxable Value", m(inv.taxable_value))
    _tax_rows(p, inv, ctx, True, m)
    p.hr()
    p.kv("Invoice Total (Rs.)", m(inv.total), bold=True, size=12)
    p.space(24)
    p.text(f"For {inv.seller_name}", size=9, x=p.right - 220)
    p.text("Authorised Signatory", size=9, x=p.right - 220)


def _gst_compact(p: Page, inv: GstInvoice, ctx: dict[str, Any]) -> None:
    def m(v: int) -> str:
        return f"Rs.{format_inr(v)}"

    c = ctx["contact"]
    p.text("Tax Invoice", size=13, bold=True)
    p.text(f"From: {inv.seller_name}  GSTIN {inv.seller_gstin or '-'}", size=9)
    p.text(ctx["seller_address"], size=8)
    p.text(f"To: {inv.buyer_name}  GSTIN {inv.buyer_gstin or 'Unregistered'}", size=9)
    p.text(ctx["buyer_address"], size=8)
    p.text(f"Contact: {c['name']}  {c['phone']}  {c['email']}", size=8)
    p.text(f"Bill No: {inv.invoice_no or ''}    Date: {_d(inv.invoice_date, 'slash')}", size=9)
    p.hr()
    for ln in inv.lines:
        unit = ctx["units"].get(ln.description, "")
        p.text(f"{ln.description} (HSN {ln.hsn})  {_qty(ln.quantity)} {unit} x {format_inr(ln.unit_price or 0)}"
               f" = {format_inr(ln.amount)}  [GST {_rate(ln.gst_rate)}]", size=8.5)  # fmt: skip
    p.hr()
    p.kv("Sub Total", m(inv.taxable_value))
    _tax_rows(p, inv, ctx, False, m)
    p.kv("Grand Total", m(inv.total), bold=True)


def _gst_letterhead(p: Page, inv: GstInvoice, ctx: dict[str, Any]) -> None:
    def m(v: int) -> str:
        return format_inr(v)

    c = ctx["contact"]
    p.text(inv.seller_name.upper(), size=17, bold=True, center=True)
    p.text(ctx["seller_address"], size=9, center=True)
    if inv.seller_gstin:
        p.text(f"GSTIN/UIN: {inv.seller_gstin}", size=9, center=True)
    p.hr()
    p.text("INVOICE", size=13, bold=True)
    p.kv(f"Invoice # {inv.invoice_no or ''}", f"Invoice Date: {_d(inv.invoice_date, 'long')}")
    p.space()
    p.text(f"Billed to: {inv.buyer_name}", bold=True)
    p.text(ctx["buyer_address"], size=9)
    p.text(f"Buyer GSTIN: {inv.buyer_gstin or 'Not provided'}", size=9)
    p.text(f"Attn: {c['name']} ({c['email']}, {c['phone']})", size=9)
    p.space()
    rows = [[ln.description, _qty(ln.quantity), m(ln.unit_price or 0), m(ln.amount), _rate(ln.gst_rate)]
            for ln in inv.lines]  # fmt: skip
    p.table(["Description", "Qty", "Unit Price", "Taxable Amt", "Tax Rate"], rows,
            [0.46, 0.1, 0.15, 0.17, 0.12], "lrrrr", size=9)  # fmt: skip
    p.kv("Total Taxable Amount", m(inv.taxable_value))
    _tax_rows(p, inv, ctx, True, m)
    p.hr()
    p.kv("Total Amount Payable (INR)", m(inv.total), bold=True, size=12)
    p.space(18)
    p.text("Goods once sold will not be taken back. Subject to local jurisdiction.", size=8)


LAYOUTS = {
    "quickbite": _food_quickbite,
    "tastygo": _food_tastygo,
    "classic": _gst_classic,
    "compact": _gst_compact,
    "letterhead": _gst_letterhead,
}


def render_text_pdf(doc: Doc) -> bytes:
    buf = io.BytesIO()
    canvas = Canvas(buf, pagesize=A4, invariant=1)
    canvas.setTitle(f"Synthetic bill {doc.id}")
    canvas.setAuthor("FinDoc synthetic generator")
    font = {"quickbite": "Helvetica", "tastygo": "Helvetica", "classic": "Times-Roman",
            "compact": "Courier", "letterhead": "Helvetica"}[doc.layout]  # fmt: skip
    LAYOUTS[doc.layout](Page(canvas, font=font), doc.bill, doc.ctx)  # type: ignore[arg-type]
    canvas.showPage()
    canvas.save()
    return buf.getvalue()


# --------------------------------------------------------------------------- raster + photo


def rasterize(pdf_bytes: bytes, dpi: int) -> Image.Image:
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        return pdf[0].render(scale=dpi / 72).to_pil().convert("RGB")
    finally:
        pdf.close()


def _crop_to_content(img: Image.Image, pad: int) -> Image.Image:
    gray = np.asarray(img.convert("L"))
    ys, xs = np.where(gray < 200)
    if len(xs) == 0:
        return img
    box = (max(xs.min() - pad, 0), max(ys.min() - pad, 0),
           min(xs.max() + pad, img.width), min(ys.max() + pad, img.height))  # fmt: skip
    return img.crop(box)


def render_image_pdf(pdf_bytes: bytes) -> bytes:
    """Same page, but as a scanned image with no text layer."""
    img = rasterize(pdf_bytes, 150)
    buf = io.BytesIO()
    canvas = Canvas(buf, pagesize=A4, invariant=1)
    canvas.drawImage(ImageReader(img), 0, 0, width=PAGE_W, height=PAGE_H)
    canvas.showPage()
    canvas.save()
    return buf.getvalue()


def render_photo(pdf_bytes: bytes, rng: random.Random) -> tuple[bytes, dict[str, Any]]:
    """A phone photo of a printed bill: crop, crumple, tilt, shadow, low light, blur, noise."""
    params = {
        "dpi": rng.choice([110, 125, 140]),
        "crumple_px": round(rng.uniform(0, 5), 2),
        "tilt_deg": round(rng.uniform(-7, 7), 2),
        "shadow": round(rng.uniform(0.0, 0.45), 2),
        "brightness": round(rng.uniform(0.65, 1.0), 2),
        "blur": round(rng.uniform(0.0, 1.4), 2),
        "noise": round(rng.uniform(2, 9), 2),
        "jpeg_quality": rng.randint(62, 85),
    }
    img = _crop_to_content(rasterize(pdf_bytes, params["dpi"]), pad=30)
    arr = np.asarray(img).astype(np.float32)
    h, w = arr.shape[:2]

    # Paper tint and crumple (smooth horizontal waves).
    arr *= np.array([1.0, 0.985, 0.95], dtype=np.float32)
    if params["crumple_px"] > 0:
        phase = rng.uniform(0, 6.28)
        shift = (params["crumple_px"] * np.sin(np.arange(h) / rng.uniform(25, 60) + phase)).astype(
            int
        )
        cols = (np.arange(w)[None, :] - shift[:, None]).clip(0, w - 1)
        arr = arr[np.arange(h)[:, None], cols]

    paper = Image.fromarray(arr.clip(0, 255).astype(np.uint8))
    bg_color = tuple(rng.randint(40, 110) for _ in range(3))
    paper = paper.rotate(
        params["tilt_deg"], expand=True, fillcolor=bg_color, resample=Image.BICUBIC
    )
    canvas = Image.new("RGB", (paper.width + 80, paper.height + 80), bg_color)
    canvas.paste(paper, (40, 40))

    arr = np.asarray(canvas).astype(np.float32)
    h, w = arr.shape[:2]
    gradient = np.linspace(1 - params["shadow"], 1.0, w, dtype=np.float32)
    if rng.random() < 0.5:
        gradient = gradient[::-1]
    arr *= gradient[None, :, None]
    noise_rng = np.random.default_rng(rng.randint(0, 2**32 - 1))
    arr += noise_rng.normal(0, params["noise"], arr.shape).astype(np.float32)
    img = Image.fromarray(arr.clip(0, 255).astype(np.uint8))
    img = ImageEnhance.Brightness(img).enhance(params["brightness"])
    if params["blur"] > 0:
        img = img.filter(ImageFilter.GaussianBlur(params["blur"]))

    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=params["jpeg_quality"], optimize=True)
    return buf.getvalue(), params


def render(doc: Doc, out_dir: Path, rng: random.Random) -> Path:
    pdf = render_text_pdf(doc)
    if doc.render == "pdf_text":
        data, ext = pdf, "pdf"
    elif doc.render == "pdf_image":
        data, ext = render_image_pdf(pdf), "pdf"
    else:
        data, params = render_photo(pdf, rng)
        doc.render_params = params
        ext = "jpg"
    path = out_dir / f"{doc.id}.{ext}"
    path.write_bytes(data)
    return path
