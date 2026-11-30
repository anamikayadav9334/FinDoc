import type { DocStatus } from "../api";

const PILLS: Record<DocStatus, { label: string; tone: "success" | "warning" | "neutral" }> = {
  queued: { label: "Queued", tone: "neutral" },
  checking_file: { label: "Checking file", tone: "neutral" },
  reading: { label: "Reading", tone: "neutral" },
  masking: { label: "Hiding personal details", tone: "neutral" },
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
