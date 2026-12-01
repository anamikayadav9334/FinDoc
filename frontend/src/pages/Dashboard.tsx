import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getDashboard, type Dashboard } from "../api";
import { FeeBar, IssueRow, OutcomePill, StatCard, TaxNote, billTitle } from "../components/Bits";
import { docTypeLabel, inr, inr0, monthLabel, niceDate } from "../format";

export function DashboardPage() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getDashboard()
      .then(setData)
      .catch((e: Error) => setError(e.message));
  }, []);

  if (error) {
    return (
      <div className="callout callout--warning" role="alert">
        Couldn't load the dashboard: {error}
      </div>
    );
  }
  if (!data) return <p className="muted">Loading…</p>;

  const empty = data.bills === 0 && data.recent.length === 0 && data.needs_check_total === 0;
  if (empty) {
    return (
      <>
        <header className="page-header">
          <h1>Your bills</h1>
          <p>Totals, possible overcharges and bills to check will appear here.</p>
        </header>
        <section className="card empty">
          <h2>No bills yet</h2>
          <p>Upload a bill, or try the sample bills to see FinDoc check every amount, GST rate and fee.</p>
          <p style={{ marginTop: 16 }}>
            <Link className="btn btn--primary btn--link" to="/upload">
              Upload or try samples
            </Link>
          </p>
        </section>
        <TaxNote />
      </>
    );
  }

  const maxFee = Math.max(...data.fee_breakdown.map((f) => f.paise), 0);
  return (
    <>
      <header className="row-between page-header--row">
        <div>
          <div className="muted small">{monthLabel(data.month)} · confirmed bills</div>
          <h1>Your bills this month</h1>
        </div>
        <Link className="btn btn--primary btn--link" to="/upload">
          + Upload bills
        </Link>
      </header>

      <section aria-label="Summary" className="stat-row">
        <StatCard
          label="Total spent"
          value={inr0(data.spent)}
          note={`${data.bills} bill${data.bills === 1 ? "" : "s"} · ${data.food_bills} food order${data.food_bills === 1 ? "" : "s"}`}
        />
        <StatCard label="Fees paid" value={inr0(data.fees)} note="Delivery, platform, packaging" />
        <StatCard label="GST paid" value={inr0(data.gst)} note={`${inr0(data.gst_on_invoices)} on GST invoices`} />
        <StatCard
          label="Possible overcharges"
          value={inr(data.overcharge_paise)}
          note={data.overcharge_bills ? `On ${data.overcharge_bills} bill${data.overcharge_bills > 1 ? "s" : ""} · please check` : "None found"}
          tone={data.overcharge_paise > 0 ? "warning" : "default"}
        />
      </section>
      {data.waiting > 0 && (
        <div className="callout callout--info">
          {data.waiting} bill{data.waiting > 1 ? "s are" : " is"} all correct and waiting for your confirmation.{" "}
          <Link to="/bills?status=ready">Confirm them</Link>
        </div>
      )}

      <div className="two-col">
        <section aria-labelledby="check-h" className="card stack col-wide">
          <div className="row-between">
            <h2 id="check-h">Needs your check</h2>
            <span className="muted small">
              {data.needs_check_total} bill{data.needs_check_total === 1 ? "" : "s"}
            </span>
          </div>
          {data.needs_check.length === 0 ? (
            <p className="muted">Nothing to check. Every bill passed.</p>
          ) : (
            data.needs_check.map((row) => <IssueRow key={row.id} row={row} />)
          )}
          <Link to="/bills" className="small strong-link">
            See all bills
          </Link>
        </section>

        <section aria-labelledby="fees-h" className="card stack col-narrow" id="reports">
          <h2 id="fees-h">Where the fees went</h2>
          {maxFee === 0 ? (
            <p className="muted">No food-delivery fees this month.</p>
          ) : (
            data.fee_breakdown.map((f) => <FeeBar key={f.label} label={f.label} paise={f.paise} max={maxFee} />)
          )}
          <div className="divider" />
          <div className="button-row">
            <Link className="btn btn--link" to="/reports">
              Reports &amp; export
            </Link>
          </div>
        </section>
      </div>

      <section aria-labelledby="recent-h" className="card">
        <h2 id="recent-h">Recent checks</h2>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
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
              {data.recent.map((r) => (
                <tr key={r.id}>
                  <td>
                    <Link to={`/bills/${r.id}`}>{billTitle(r)}</Link>
                  </td>
                  <td>{docTypeLabel(r.doc_type)}</td>
                  <td className="nowrap">{niceDate(r.bill_date, false)}</td>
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
      <TaxNote>Confirm anything important with your CA.</TaxNote>
    </>
  );
}
