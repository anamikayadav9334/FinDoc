export type CheckResult = { name: string; result: "pass" | "warn" | "fail"; message: string };

export type AppStatus = {
  setup_done: boolean;
  pin_set: boolean;
  locked: boolean;
  pin_required: boolean;
  version: string;
  mode: "demo" | "private_real" | "real_paid";
  banner: string;
  data_goes: string;
  data_dir: string;
  checks: CheckResult[];
};

export async function fetchStatus(): Promise<AppStatus> {
  const res = await fetch("/api/status");
  if (!res.ok) throw new Error(`Status request failed (${res.status})`);
  return (await res.json()) as AppStatus;
}

export type DocStatus =
  | "queued"
  | "checking_file"
  | "reading"
  | "masking"
  | "classifying"
  | "extracting"
  | "extracted"
  | "unsupported"
  | "needs_manual"
  | "waiting_for_ai"
  | "checking"
  | "ready"
  | "needs_review"
  | "confirmed"
  | "received"
  | "rejected"
  | "duplicate_file"
  | "failed";

export const TERMINAL: ReadonlySet<string> = new Set([
  "received",
  "rejected",
  "duplicate_file",
  "failed",
  "extracted",
  "unsupported",
  "needs_manual",
  "ready",
  "needs_review",
  "confirmed",
]);

export type DocumentOut = {
  id: number;
  filename: string;
  status: DocStatus;
  status_reason: string;
  step: string | null;
  mime: string;
  size_bytes: number;
  pages: number | null;
  is_synthetic: boolean;
  source: "upload" | "sample";
  duplicate_of: number | null;
  created_at: string;
  read: ReadSummary | null;
  doc_type: "food_delivery" | "gst_invoice" | "unsupported" | null;
  checks: { failed: number; warned: number; passed: number } | null;
};

export type ReadSummary = {
  pages_read: number;
  text_source: "pdf_text" | "ocr" | "mixed";
  ocr_confidence: number | null;
  hard_scan: boolean;
};

export type SampleOut = { id: string; filename: string; doc_type: string; render: string };

export type UploadResult = {
  accepted: DocumentOut[];
  rejected: { filename: string; reason: string }[];
};

async function json<T>(res: Response): Promise<T> {
  if (res.status === 401) window.dispatchEvent(new Event("findoc:locked"));
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
      else if (body.detail && typeof body.detail === "object" && "message" in body.detail) {
        const d = body.detail as { message: string; reasons?: string[] };
        detail = [d.message, ...(d.reasons ?? [])].join(" ");
      }
    } catch {
      /* keep the generic message */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const listDocuments = () => fetch("/api/documents").then((r) => json<DocumentOut[]>(r));
export const listSamples = () => fetch("/api/samples").then((r) => json<SampleOut[]>(r));

export function uploadFiles(files: File[]): Promise<UploadResult> {
  const form = new FormData();
  files.forEach((f) => form.append("files", f, f.name));
  return fetch("/api/documents", { method: "POST", body: form }).then((r) => json<UploadResult>(r));
}

export const processSample = (id: string) =>
  fetch(`/api/samples/${encodeURIComponent(id)}/process`, { method: "POST" }).then((r) =>
    json<DocumentOut>(r),
  );

export async function deleteDocument(id: number): Promise<void> {
  const res = await fetch(`/api/documents/${id}`, { method: "DELETE" });
  if (!res.ok && res.status !== 404) throw new Error(`Delete failed (${res.status})`);
}

// ---------------------------------------------------------------- review (M8)

export type CheckRow = {
  rule_id: string;
  rule_version: number;
  result: "pass" | "warn" | "fail";
  message: string;
  expected: string;
  actual: string;
  dismissed: boolean;
  overcharge_paise: number | null;
};

export type Box = { page_no: number; box: [number, number, number, number] };

export type BillFields = Record<string, unknown>;

export type ReviewData = {
  document: {
    id: number;
    filename: string;
    status: DocStatus;
    status_reason: string;
    doc_type: "food_delivery" | "gst_invoice" | "unsupported" | null;
    is_synthetic: boolean;
    source: string;
  };
  fields: BillFields | null;
  /** Fields filled by plain rules because the AI couldn't read the bill; check each. */
  prefilled: string[];
  prefill_warning: string;
  confidence: Record<string, number>;
  review_confidence: number;
  highlights: Record<string, Box[]>;
  checks: CheckRow[];
  pages: {
    page_no: number;
    width: number;
    height: number;
    has_image: boolean;
    text_source: string;
    ocr_confidence: number | null;
    hard_scan: boolean;
    masked_text: string;
  }[];
  corrections: number;
};

export type BillRow = {
  id: number;
  filename: string;
  status: DocStatus;
  status_reason: string;
  doc_type: string | null;
  vendor: string | null;
  platform: string | null;
  bill_no: string | null;
  bill_date: string | null;
  total: number | null;
  problems: number;
  overcharge_paise: number;
  notes: number;
  is_synthetic: boolean;
  top_issue?: string;
};

export type Dashboard = {
  month: string;
  spent: number;
  bills: number;
  food_bills: number;
  fees: number;
  gst: number;
  gst_on_invoices: number;
  fee_breakdown: { label: string; paise: number }[];
  overcharge_paise: number;
  overcharge_bills: number;
  needs_check: BillRow[];
  needs_check_total: number;
  waiting: number;
  recent: BillRow[];
};

const post = (url: string, body: unknown) =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const getReview = (id: number) => fetch(`/api/documents/${id}/review`).then((r) => json<ReviewData>(r));

export type FieldsIn = { doc_type?: string | null; fields?: BillFields | null; dismissed?: string[] };

export const recheck = (id: number, body: FieldsIn) =>
  post(`/api/documents/${id}/recheck`, body).then((r) => json<CheckRow[]>(r));

export const confirmBill = (id: number, body: FieldsIn) =>
  post(`/api/documents/${id}/confirm`, body).then((r) => json<ReviewData>(r));

export const listBills = (params: Record<string, string> = {}) =>
  fetch(`/api/bills?${new URLSearchParams(params)}`).then((r) => json<BillRow[]>(r));

export const getDashboard = () => fetch("/api/dashboard").then((r) => json<Dashboard>(r));

export const bulkConfirm = (ids: number[]) =>
  post("/api/documents/bulk-confirm", { ids }).then((r) => json<{ confirmed: number[]; skipped: number[] }>(r));

export const retryAi = (id: number) => post(`/api/documents/${id}/retry-ai`, {}).then((r) => json<{ status: string }>(r));

export const bulkRetryAi = (ids: number[]) =>
  post("/api/documents/bulk-retry-ai", { ids }).then((r) => json<{ queued: number[]; skipped: number[] }>(r));

export const bulkDelete = (ids: number[]) =>
  post("/api/documents/bulk-delete", { ids }).then((r) => json<{ deleted: number[] }>(r));

// ---------------------------------------------------------------- reports + Ask (M9)

type Money = number;
export type Report = {
  period: { start: string; end: string; label: string };
  totals: { bills: number; spent: Money; fees: Money; tax: Money; overcharge: Money };
  monthly: { month: string; bills: number; spent: Money; subtotal: Money; fees: Money; tax: Money; discount: Money; change: number | null }[];
  fees_by_platform: { platform: string; orders: number; delivery: Money; delivery_gst: Money; platform_fee: Money; platform_gst: Money; packaging: Money; extra: Money; total: Money }[];
  gst_by_month: { month: string; taxable: Money; cgst: Money; sgst: Money; igst: Money; gst: Money }[];
  gst_by_vendor: { vendor: string; gstin: string | null; bills: number; taxable: Money; cgst: Money; sgst: Money; igst: Money; gst: Money }[];
  gst_problems: { bill_id: number; bill_date: string; vendor: string; bill_no: string | null; rule_id: string; message: string; status: string }[];
  vendors: { vendor: string; doc_type: string; bills: number; total: Money; avg: Money; tax: Money }[];
  issues: { bill_id: number; bill_date: string; vendor: string; bill_no: string | null; rule_id: string; result: string; status: string; message: string }[];
  months_available: string[];
};

export const getReport = (month: string) =>
  fetch(`/api/reports${month ? `?month=${encodeURIComponent(month)}` : ""}`).then((r) => json<Report>(r));

export const exportUrl = (kind: "export.xlsx" | "summary.pdf" | "ca-pack.zip", month: string) =>
  `/api/reports/${kind}${month ? `?month=${encodeURIComponent(month)}` : ""}`;

export type AskAnswer = {
  id: number;
  route: "data" | "help" | "out_of_scope";
  status: string;
  headline: string;
  columns: string[];
  rows: string[][];
  sql: string;
  resolved?: string;
  confirmed_bills?: number;
  truncated?: boolean;
  beta: boolean;
};

export const askQuestion = (question: string) => post("/api/ask", { question }).then((r) => json<AskAnswer>(r));
export const sendFeedback = (id: number, feedback: "helpful" | "wrong") =>
  post(`/api/ask/${id}/feedback`, { feedback }).then((r) => json<{ status: string }>(r));

// ---------------------------------------------------------------- setup, settings, PIN (M10)

export type Mode = "demo" | "private_real" | "real_paid";

export type SetupCheck = {
  ram_gb: number;
  ollama: boolean;
  api_key: string | null;
  recommended: Mode;
  why: string;
  setup_done: boolean;
  pin_set: boolean;
  data_dir: string;
};

export type SettingsView = {
  mode: Mode;
  paid_confirmed_at: string | null;
  api_key: string | null;
  providers: { tier: number; model: string; policy: string; local: boolean; ready: boolean }[];
  monthly_spend_cap_inr: number;
  retention_days: number;
  home_state: string;
  states: { code: string; name: string }[];
  review_confidence: number;
  pin_set: boolean;
  idle_lock_minutes: number;
  auth: string;
  bind: string;
  data_dir: string;
  data_size_bytes: number;
  usage: { paid_spend_paise: number; local_calls: number; cache_hits: number };
  rules: Record<string, string>;
  backups: { name: string; size: number }[];
};

const put = (url: string, body: unknown) =>
  fetch(url, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const setupCheck = () => fetch("/api/setup/check").then((r) => json<SetupCheck>(r));
export const setupComplete = (mode: Mode, paid_confirmed: boolean) =>
  post("/api/setup/complete", { mode, paid_confirmed }).then((r) => json<{ status: string }>(r));
export const getSettings = () => fetch("/api/settings").then((r) => json<SettingsView>(r));
export const saveSettings = (body: Partial<{ mode: Mode; paid_confirmed: boolean; monthly_spend_cap_inr: number; retention_days: number; home_state: string }>) =>
  put("/api/settings", body).then((r) => json<SettingsView>(r));
export const testAi = () => post("/api/llm/test", {}).then((r) => json<{ ok: boolean; model: string; policy: string }>(r));
export const unlock = (pin: string) => post("/api/auth/unlock", { pin }).then((r) => json<{ status: string }>(r));
export const lockNow = () => post("/api/auth/lock", {}).then((r) => json<{ status: string }>(r));
export const setPin = (newPin: string, current?: string) =>
  post("/api/auth/pin", { new: newPin, current: current ?? null }).then((r) => json<{ status: string }>(r));
export const removePin = (pin: string) =>
  fetch("/api/auth/pin", { method: "DELETE", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pin }) }).then((r) =>
    json<{ status: string }>(r),
  );
export const deleteEverything = (pin?: string) =>
  post("/api/data/delete-all", { confirm: "DELETE", pin: pin || null }).then((r) => json<{ status: string }>(r));
export const backupNow = () => post("/api/backups", {}).then((r) => json<{ name: string }>(r));
export const restoreBackup = (name: string) =>
  post(`/api/backups/${encodeURIComponent(name)}/restore`, {}).then((r) => json<{ status: string; message: string }>(r));
