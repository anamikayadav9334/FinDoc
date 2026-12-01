const INR = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2 });

/** Money on bills: ₹ with two decimals, Indian digit grouping. */
export const inr = (paise: number | null | undefined) => (paise == null ? "—" : INR.format(paise / 100));

export const paiseToRupees = (paise: number | null | undefined) => (paise == null ? "" : (paise / 100).toFixed(2));

/** Typed amount -> paise, with string maths only (no floats).
 * Accepts "1,234.50", "₹1234.5", "Rs. 99/-", "1,23,456", "INR 45". More than two decimals
 * ("8.125") are rounded half-up to the paisa, as the backend does. Returns null if unclear. */
export function rupeesToPaise(text: string): number | null {
  let s = text.trim().replace(/[\u2212\u2013]/g, "-");
  s = s.replace(/₹|\binr\b|\brs\.?|\/-/gi, "").replace(/[,\s]/g, "");
  const m = /^(-?)(\d*)(?:\.(\d*))?$/.exec(s);
  if (!m || (m[2] === "" && !m[3])) return null;
  const [, sign, whole, frac = ""] = m;
  let paise = Number(whole || "0") * 100 + Number((frac + "00").slice(0, 2));
  if (frac.length > 2 && Number(frac[2]) >= 5) paise += 1;
  if (!Number.isSafeInteger(paise)) return null;
  return sign ? -paise : paise;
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
