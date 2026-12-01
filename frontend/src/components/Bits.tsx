import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import type { BillRow, CheckRow } from "../api";
import { inr } from "../format";

export function StatCard({
  label,
  value,
  note,
  tone = "default",
}: {
  label: string;
  value: string;
  note?: string;
  tone?: "default" | "warning";
}) {
  return (
    <div className={`card stat ${tone === "warning" ? "stat--warning" : ""}`}>
      <div className="stat__label">{label}</div>
      <div className="stat__value">{value}</div>
      {note && <div className="stat__note">{note}</div>}
    </div>
  );
}

export function FeeBar({ label, paise, max }: { label: string; paise: number; max: number }) {
  const pct = max > 0 ? Math.max(2, Math.round((paise / max) * 100)) : 0;
  return (
    <div className="feebar">
      <div className="row-between">
        <span>{label}</span>
        <strong>{inr(paise)}</strong>
      </div>
      <div className="feebar__track" aria-hidden="true">
        <div className="feebar__fill" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

const CHECK_PILL: Record<string, { label: string; tone: string }> = {
  pass: { label: "Pass", tone: "success" },
  warn: { label: "Note", tone: "neutral" },
  fail: { label: "Problem", tone: "warning" },
};

export function ResultPill({ check }: { check: CheckRow }) {
  const p = check.dismissed ? { label: "Dismissed", tone: "neutral" } : CHECK_PILL[check.result];
  return <span className={`pill pill--${p.tone} pill--fixed`}>{p.label}</span>;
}

/** Bill outcome in words + colour (never colour alone). */
export function OutcomePill({ row }: { row: BillRow }) {
  if (row.status === "duplicate_file") return <span className="pill pill--neutral">Duplicate · reused</span>;
  if (row.status === "needs_manual") return <span className="pill pill--warning">Needs manual entry</span>;
  if (row.problems > 0) {
    return (
      <span className="pill pill--warning">
        {row.overcharge_paise > 0 ? `! Overcharge ${inr(row.overcharge_paise)}` : `! ${row.problems} possible error${row.problems > 1 ? "s" : ""}`}
      </span>
    );
  }
  if (row.status === "confirmed") return <span className="pill pill--success">✓ Confirmed</span>;
  if (row.status === "ready") return <span className="pill pill--success">✓ All correct</span>;
  if (row.status === "needs_review") return <span className="pill pill--neutral">Unclear · check fields</span>;
  return <span className="pill pill--neutral">{row.status.replace(/_/g, " ")}</span>;
}

export function IssueRow({ row }: { row: BillRow }) {
  const amount = row.overcharge_paise > 0 ? inr(row.overcharge_paise) : row.problems > 0 ? "Error" : "Unclear";
  return (
    <Link to={`/bills/${row.id}`} className={`issue ${row.problems > 0 ? "issue--warning" : ""}`}>
      <span className={`pill ${row.problems > 0 ? "pill--warning" : "pill--neutral"}`}>{amount}</span>
      <span className="issue__text">
        <strong>{billTitle(row)}</strong>
        <span className="muted">{row.top_issue}</span>
      </span>
      <span className="issue__link">Review</span>
    </Link>
  );
}

export function billTitle(row: { vendor: string | null; platform?: string | null; bill_no?: string | null; filename: string; doc_type: string | null }) {
  if (!row.vendor) return row.filename;
  if (row.doc_type === "food_delivery") return `${row.platform ?? "Food"} · ${row.vendor}`;
  return row.bill_no ? `${row.vendor} · ${row.bill_no}` : row.vendor;
}

export function TaxNote({ children }: { children?: ReactNode }) {
  return <p className="footer-note">FinDoc is a checking tool, not tax advice. {children}</p>;
}
