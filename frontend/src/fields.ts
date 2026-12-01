import { paiseToRupees, rupeesToPaise } from "./format";
import type { BillFields } from "./api";

export type DocType = "food_delivery" | "gst_invoice";
type Kind = "text" | "money" | "date" | "rate" | "bool";
export type FieldDef = { key: string; label: string; kind: Kind; optional?: boolean };
export type LineDef = { key: string; label: string; kind: Kind; optional?: boolean };

export const HEADER: Record<DocType, FieldDef[]> = {
  food_delivery: [
    { key: "platform", label: "Platform", kind: "text" },
    { key: "restaurant_name", label: "Restaurant", kind: "text" },
    { key: "restaurant_gstin", label: "Restaurant GSTIN", kind: "text", optional: true },
    { key: "order_id", label: "Order ID", kind: "text" },
    { key: "bill_date", label: "Order date", kind: "date" },
    { key: "coupon_code", label: "Coupon", kind: "text", optional: true },
  ],
  gst_invoice: [
    { key: "seller_name", label: "Seller", kind: "text" },
    { key: "seller_gstin", label: "Seller GSTIN", kind: "text", optional: true },
    { key: "buyer_name", label: "Buyer", kind: "text" },
    { key: "buyer_gstin", label: "Buyer GSTIN", kind: "text", optional: true },
    { key: "invoice_no", label: "Invoice number", kind: "text", optional: true },
    { key: "invoice_date", label: "Invoice date", kind: "date" },
  ],
};

export const AMOUNTS: Record<DocType, FieldDef[]> = {
  food_delivery: [
    { key: "item_total", label: "Item total", kind: "money" },
    { key: "packaging_fee", label: "Packaging", kind: "money" },
    { key: "delivery_fee", label: "Delivery fee", kind: "money" },
    { key: "delivery_fee_gst", label: "GST on delivery fee", kind: "money" },
    { key: "platform_fee", label: "Platform fee", kind: "money" },
    { key: "platform_fee_inclusive", label: "Platform fee includes GST", kind: "bool" },
    { key: "platform_fee_gst", label: "GST on platform fee", kind: "money" },
    { key: "food_gst_rate", label: "Food GST rate (%)", kind: "rate" },
    { key: "food_gst", label: "GST on food", kind: "money" },
    { key: "discount", label: "Discount", kind: "money" },
    { key: "total", label: "Amount paid", kind: "money" },
  ],
  gst_invoice: [
    { key: "taxable_value", label: "Taxable value", kind: "money" },
    { key: "cgst", label: "CGST", kind: "money" },
    { key: "sgst", label: "SGST", kind: "money" },
    { key: "igst", label: "IGST", kind: "money" },
    { key: "total", label: "Invoice total", kind: "money" },
  ],
};

export const LINES_KEY: Record<DocType, "items" | "lines"> = { food_delivery: "items", gst_invoice: "lines" };

export const LINE_COLS: Record<DocType, LineDef[]> = {
  food_delivery: [
    { key: "description", label: "Item", kind: "text" },
    { key: "quantity", label: "Qty", kind: "rate" },
    { key: "unit_price", label: "Price", kind: "money", optional: true },
    { key: "amount", label: "Amount", kind: "money" },
  ],
  gst_invoice: [
    { key: "description", label: "Description", kind: "text" },
    { key: "hsn", label: "HSN/SAC", kind: "text", optional: true },
    { key: "quantity", label: "Qty", kind: "rate" },
    { key: "unit_price", label: "Rate", kind: "money", optional: true },
    { key: "amount", label: "Amount", kind: "money" },
    { key: "gst_rate", label: "GST %", kind: "rate", optional: true },
  ],
};

export type Draft = Record<string, unknown> & {
  lines?: Record<string, string>[];
  items?: Record<string, string>[];
  extra_charges?: Record<string, string>[];
};

const asText = (v: unknown, kind: Kind) =>
  kind === "money" ? paiseToRupees(v as number | null) : v == null ? "" : String(v);

/** API fields (paise) -> editable strings (rupees). */
export function toDraft(docType: DocType, fields: BillFields): Draft {
  const d: Draft = {};
  for (const f of [...HEADER[docType], ...AMOUNTS[docType]]) {
    d[f.key] = f.kind === "bool" ? Boolean(fields[f.key]) : asText(fields[f.key], f.kind);
  }
  const lk = LINES_KEY[docType];
  d[lk] = ((fields[lk] as Record<string, unknown>[]) ?? []).map((ln) =>
    Object.fromEntries(LINE_COLS[docType].map((c) => [c.key, asText(ln[c.key], c.kind)])),
  );
  if (docType === "food_delivery") {
    d.extra_charges = ((fields.extra_charges as Record<string, unknown>[]) ?? []).map((c) => ({
      kind: String(c.kind ?? "other"),
      label: String(c.label ?? ""),
      amount: paiseToRupees(c.amount as number),
    }));
  }
  return d;
}

export type DraftError = { key: string; message: string };

function parseValue(raw: unknown, kind: Kind, optional: boolean, key: string, label: string, errors: DraftError[]) {
  const text = String(raw ?? "").trim();
  if (kind === "bool") return Boolean(raw);
  if (text === "") {
    if (kind === "money") return optional ? null : 0;
    if (optional) return null;
    errors.push({ key, message: `${label} is needed.` });
    return null;
  }
  if (kind === "money") {
    const p = rupeesToPaise(text);
    if (p === null) errors.push({ key, message: `${label}: enter an amount like 1234.50` });
    return p;
  }
  if (kind === "rate") {
    if (!/^\d+(\.\d+)?$/.test(text)) errors.push({ key, message: `${label}: enter a number` });
    return text;
  }
  return text;
}

/** Editable strings -> API fields (paise). */
export function fromDraft(docType: DocType, d: Draft): { fields: BillFields; errors: DraftError[] } {
  const errors: DraftError[] = [];
  const out: BillFields = {};
  for (const f of [...HEADER[docType], ...AMOUNTS[docType]]) {
    out[f.key] = parseValue(d[f.key], f.kind, !!f.optional, f.key, f.label, errors);
  }
  const lk = LINES_KEY[docType];
  out[lk] = ((d[lk] as Record<string, string>[]) ?? []).map((ln, i) =>
    Object.fromEntries(
      LINE_COLS[docType].map((c) => [
        c.key,
        parseValue(ln[c.key], c.kind, !!c.optional, `${lk}.${i}.${c.key}`, `Line ${i + 1} ${c.label.toLowerCase()}`, errors),
      ]),
    ),
  );
  if (docType === "food_delivery") {
    out.extra_charges = (d.extra_charges ?? []).map((c, i) => ({
      kind: c.kind || "other",
      label: c.label || "Extra charge",
      amount: parseValue(c.amount, "money", false, `extra_charges.${i}.amount`, "Extra charge", errors),
    }));
  }
  return { fields: out, errors };
}

export function emptyFields(docType: DocType): BillFields {
  const today = new Date().toISOString().slice(0, 10);
  if (docType === "food_delivery") {
    return {
      platform: "", restaurant_name: "", restaurant_gstin: null, order_id: "", bill_date: today,
      items: [{ description: "", quantity: "1", amount: 0 }], item_total: 0, packaging_fee: 0,
      delivery_fee: 0, delivery_fee_gst: 0, platform_fee: 0, platform_fee_gst: 0,
      platform_fee_inclusive: false, extra_charges: [], food_gst: 0, food_gst_rate: "5",
      discount: 0, coupon_code: null, total: 0,
    };
  }
  return {
    seller_name: "", seller_gstin: null, buyer_name: "", buyer_gstin: null, invoice_no: null,
    invoice_date: today, lines: [{ description: "", hsn: null, quantity: "1", unit_price: null, amount: 0, gst_rate: "18" }],
    taxable_value: 0, cgst: 0, sgst: 0, igst: 0, total: 0,
  };
}

/** Fields a check is about, to highlight them when the check is hovered. */
export const RULE_FIELDS: Record<string, string[]> = {
  food_gst: ["food_gst", "item_total", "packaging_fee"],
  delivery_fee_gst: ["delivery_fee_gst", "delivery_fee", "bill_date"],
  platform_fee_gst: ["platform_fee_gst", "platform_fee"],
  total_math: ["total"],
  discount_applied: ["discount", "coupon_code", "total"],
  gstin_format: ["restaurant_gstin", "seller_gstin", "buyer_gstin"],
  duplicate: ["order_id", "invoice_no"],
  tax_split: ["cgst", "sgst", "igst", "seller_gstin", "buyer_gstin"],
  line_math: ["taxable_value"],
  tax_math: ["cgst", "sgst", "igst", "total", "taxable_value"],
  required_fields: ["invoice_no", "seller_gstin"],
  outlier: ["total"],
  rate_history: [],
  extra_charges: [],
};

/** Put edited values onto the original fields, so anything the form doesn't show is kept
 * (never silently dropped on save). Lines are merged by position. */
export function mergeOnto(original: BillFields | null, edited: BillFields): BillFields {
  if (!original) return edited;
  const out: BillFields = { ...original, ...edited };
  for (const key of ["items", "lines"]) {
    const was = original[key] as Record<string, unknown>[] | undefined;
    const now = edited[key] as Record<string, unknown>[] | undefined;
    if (was && now) out[key] = now.map((ln, i) => ({ ...(was[i] ?? {}), ...ln }));
  }
  return out;
}
