import type { DocStatus } from "../api";

const PILLS: Record<DocStatus, { label: string; tone: "success" | "warning" | "neutral" }> = {
  queued: { label: "Queued", tone: "neutral" },
  checking_file: { label: "Checking file", tone: "neutral" },
  reading: { label: "Reading", tone: "neutral" },
  masking: { label: "Hiding personal details", tone: "neutral" },
  classifying: { label: "Identifying bill", tone: "neutral" },
  extracting: { label: "Reading fields", tone: "neutral" },
  extracted: { label: "Fields read", tone: "success" },
  unsupported: { label: "Not supported", tone: "neutral" },
  needs_manual: { label: "Needs manual entry", tone: "warning" },
  waiting_for_ai: { label: "Waiting for AI", tone: "neutral" },
  checking: { label: "Checking", tone: "neutral" },
  ready: { label: "All correct", tone: "success" },
  needs_review: { label: "Needs review", tone: "warning" },
  confirmed: { label: "Confirmed", tone: "success" },
  received: { label: "Received", tone: "success" },
  rejected: { label: "Rejected", tone: "warning" },
  duplicate_file: { label: "Duplicate", tone: "neutral" },
  failed: { label: "Failed", tone: "warning" },
};

/** Status always shown as words plus colour, never colour alone. */
export function StatusPill({ status }: { status: DocStatus }) {
  const pill = PILLS[status] ?? { label: status, tone: "neutral" as const };
  return <span className={`pill pill--${pill.tone}`}>{pill.label}</span>;
}
