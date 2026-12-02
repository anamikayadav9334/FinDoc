import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { TERMINAL, bulkConfirm, bulkDelete, bulkRetryAi, listBills, type BillRow } from "../api";
import { OutcomePill, TaxNote, billTitle } from "../components/Bits";
import { docTypeLabel, inr, niceDate } from "../format";

const STATUSES: [string, string][] = [
  ["", "Any status"],
  ["needs_review", "Needs review"],
  ["ready", "All correct (not confirmed)"],
  ["confirmed", "Confirmed"],
  ["needs_manual", "Needs manual entry"],
  ["waiting_for_ai", "Waiting for AI"],
  ["duplicate_file", "Duplicate"],
];

export function BillsPage() {
  const [params, setParams] = useSearchParams();
  const [rows, setRows] = useState<BillRow[] | null>(null);
  const [selected, setSelected] = useState<number[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const filters = {
    q: params.get("q") ?? "",
    status: params.get("status") ?? "",
    doc_type: params.get("doc_type") ?? "",
    month: params.get("month") ?? "",
  };

  const load = useCallback(() => {
    listBills(Object.fromEntries(Object.entries(filters).filter(([, v]) => v)))
      .then((r) => {
        setRows(r);
        setSelected((s) => s.filter((id) => r.some((x) => x.id === id)));
      })
      .catch((e: Error) => setError(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params]);
  useEffect(load, [load]);

  const busy = rows?.some((r) => !TERMINAL.has(r.status)) ?? false;
  useEffect(() => {
    if (!busy) return;
    const t = window.setInterval(load, 2000);
    return () => window.clearInterval(t);
  }, [busy, load]);

  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  const toggle = (id: number) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const allSelected = !!rows && rows.length > 0 && selected.length === rows.length;
  const manualSelected =
    rows?.filter((r) => selected.includes(r.id) && (r.status === "needs_manual" || r.status === "waiting_for_ai")).length ?? 0;
  const readySelected = rows?.filter((r) => selected.includes(r.id) && r.status === "ready").length ?? 0;

  async function onConfirm() {
    const res = await bulkConfirm(selected);
    setMessage(
      `${res.confirmed.length} bill(s) confirmed.` +
        (res.skipped.length ? ` ${res.skipped.length} skipped: only "All correct" bills can be confirmed in bulk.` : ""),
    );
    setSelected([]);
    load();
  }

  async function onRetryAi() {
    const res = await bulkRetryAi(selected);
    setMessage(`${res.queued.length} bill(s) sent to the AI again.`);
    setSelected([]);
    load();
  }

  async function onDelete() {
    if (!window.confirm(`Delete ${selected.length} bill(s)? This removes the files and everything read from them.`)) return;
    const res = await bulkDelete(selected);
    setMessage(`${res.deleted.length} bill(s) deleted.`);
    setSelected([]);
    load();
  }

  return (
    <>
      <header className="page-header">
        <h1>Bills &amp; review</h1>
        <p>Every bill you've added. Open one to see its checks, fix fields and confirm it.</p>
      </header>

      <section className="card filters" aria-label="Filters">
        <label className="filter filter--grow">
          <span>Search</span>
          <input
            type="search"
            placeholder="Vendor, invoice no., file name"
            value={filters.q}
            onChange={(e) => setFilter("q", e.target.value)}
          />
        </label>
        <label className="filter">
          <span>Status</span>
          <select value={filters.status} onChange={(e) => setFilter("status", e.target.value)}>
            {STATUSES.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </label>
        <label className="filter">
          <span>Type</span>
          <select value={filters.doc_type} onChange={(e) => setFilter("doc_type", e.target.value)}>
            <option value="">All types</option>
            <option value="food_delivery">Food bills</option>
            <option value="gst_invoice">GST invoices</option>
          </select>
        </label>
        <label className="filter">
          <span>Month</span>
          <input type="month" value={filters.month} onChange={(e) => setFilter("month", e.target.value)} />
        </label>
      </section>

      {message && (
        <div className="callout callout--info" role="status">
          {message}
        </div>
      )}
      {error && (
        <div className="callout callout--warning" role="alert">
          {error}
        </div>
      )}

      {selected.length > 0 && (
        <div className="bulkbar" role="region" aria-label="Bulk actions">
          <span>{selected.length} selected</span>
          <button type="button" className="btn btn--primary" disabled={readySelected === 0} onClick={onConfirm}>
            Confirm {readySelected || ""} all-correct
          </button>
          {manualSelected > 0 && (
            <button type="button" className="btn" onClick={onRetryAi}>
              Try the AI again ({manualSelected})
            </button>
          )}
          <button type="button" className="btn btn--danger" onClick={onDelete}>
            Delete selected
          </button>
        </div>
      )}

      {rows === null ? (
        <p className="muted">Loading…</p>
      ) : rows.length === 0 ? (
        <section className="card empty">
          <h2>No bills match</h2>
          <p>
            Try clearing the filters, or <Link to="/upload">add bills</Link>.
          </p>
        </section>
      ) : (
        <section className="card">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">
                    <input
                      type="checkbox"
                      aria-label="Select all bills"
                      checked={allSelected}
                      onChange={() => setSelected(allSelected ? [] : rows.map((r) => r.id))}
                    />
                  </th>
                  <th scope="col">Bill</th>
                  <th scope="col">Type</th>
                  <th scope="col">Date</th>
                  <th scope="col" className="right">
                    Amount
                  </th>
                  <th scope="col">Result</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className={selected.includes(r.id) ? "row--selected" : ""}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Select ${billTitle(r)}`}
                        checked={selected.includes(r.id)}
                        onChange={() => toggle(r.id)}
                      />
                    </td>
                    <td>
                      <Link to={`/bills/${r.id}`} className="strong-link">
                        {billTitle(r)}
                      </Link>
                      <div className="muted small">{r.filename}</div>
                    </td>
                    <td>{docTypeLabel(r.doc_type)}</td>
                    <td className="nowrap">{niceDate(r.bill_date)}</td>
                    <td className="right nowrap">{inr(r.total)}</td>
                    <td>
                      <OutcomePill row={r} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <TaxNote />
    </>
  );
}
