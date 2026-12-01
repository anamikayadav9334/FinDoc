const INR = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2 });
const INR0 = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });

/** Money on bills: ₹ with two decimals, Indian digit grouping. */
export const inr = (paise: number | null | undefined) => (paise == null ? "—" : INR.format(paise / 100));
/** Rounded rupees for headline totals. */
export const inr0 = (paise: number) => INR0.format(Math.round(paise / 100));

export const paiseToRupees = (paise: number | null | undefined) => (paise == null ? "" : (paise / 100).toFixed(2));

/** "1,234.50" or "₹1234.5" -> 123450. Returns null if not a number. */
export function rupeesToPaise(text: string): number | null {
  const cleaned = text.replace(/[₹,\s]/g, "").replace(/^rs\.?/i, "");
  if (cleaned === "" || !/^-?\d+(\.\d{0,2})?$/.test(cleaned)) return null;
  return Math.round(parseFloat(cleaned) * 100);
}

export function niceDate(iso: string | null | undefined, withYear = true) {
  if (!iso) return "—";
  const d = new Date(`${iso}T00:00:00`);
  return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", ...(withYear ? { year: "numeric" } : {}) });
}

export function monthLabel(month: string) {
  const d = new Date(`${month}-01T00:00:00`);
  return d.toLocaleDateString("en-IN", { month: "long", year: "numeric" });
}

export const docTypeLabel = (t: string | null) =>
  t === "food_delivery" ? "Food bill" : t === "gst_invoice" ? "GST invoice" : "Unknown type";
