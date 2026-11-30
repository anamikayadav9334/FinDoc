export type CheckResult = { name: string; result: "pass" | "warn" | "fail"; message: string };

export type AppStatus = {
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
  | "checking"
  | "ready"
  | "needs_review"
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
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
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
