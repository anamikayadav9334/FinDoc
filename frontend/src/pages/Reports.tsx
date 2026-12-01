import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { exportUrl, getReport, type Report } from "../api";
import { FeeBar, StatCard, TaxNote } from "../components/Bits";
import { inr, inr0, monthLabel, niceDate } from "../format";

export function ReportsPage() {
  const [month, setMonth] = useState("");
  const [data, setData] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setData(null);
    getReport(month)
      .then(setData)
      .catch((e: Error) => setError(e.message));
  }, [month]);

  if (error) return <div className="callout callout--warning" role="alert">Couldn't load reports: {error}</div>;
  if (!data) return <p className="muted">Loading…</p>;

  const t = data.totals;
  const feeRows = data.fees_by_platform.flatMap((f) => [
    { label: `${f.platform || "Food"} · delivery + GST`, paise: f.delivery + f.delivery_gst },
    { label: `${f.platform || "Food"} · platform fee + GST`, paise: f.platform_fee + f.platform_gst },
    { label: `${f.platform || "Food"} · packaging`, paise: f.packaging },
    { label: `${f.platform || "Food"} · surge, rain & other`, paise: f.extra },
  ]).filter((r) => r.paise > 0);
  const maxFee = Math.max(0, ...feeRows.map((r) => r.paise));

  return (
    <>
      <header className="row-between page-header--row">
        <div>
          <h1>Reports</h1>
          <p className="muted">Built only from bills you've confirmed, with plain arithmetic. No AI.</p>
        </div>
        <label className="filter">
          <span>Period</span>
          <select value={month} onChange={(e) => setMonth(e.target.value)}>
            <option value="">All confirmed bills</option>
            {data.months_available.map((m) => (
              <option key={m} value={m}>
                {monthLabel(m)}
              </option>
            ))}
          </select>
        </label>
      </header>

      {t.bills === 0 ? (
        <section className="card empty">
          <h2>No confirmed bills{month ? " this month" : ""}</h2>
          <p>
            Reports use confirmed bills only. <Link to="/bills">Review and confirm bills</Link> to see them here.
          </p>
        </section>
      ) : (
        <>
          <section aria-label="Totals" className="stat-row">
            <StatCard label="Total spent" value={inr0(t.spent)} note={`${t.bills} confirmed bill${t.bills === 1 ? "" : "s"}`} />
            <StatCard label="Fees paid" value={inr0(t.fees)} note="Delivery, platform, packaging, extras" />
            <StatCard label="GST paid" value={inr0(t.tax)} note="Food, fees and invoices" />
            <StatCard
              label="Possible overcharges"
              value={inr(t.overcharge)}
              note={t.overcharge ? "Open problems · please check" : "None open"}
              tone={t.overcharge > 0 ? "warning" : "default"}
            />
          </section>

          <section className="card stack" aria-labelledby="export-h">
            <div className="row-between">
              <h2 id="export-h">Export</h2>
              <span className="muted small">{data.period.label}</span>
            </div>
            <div className="button-row">
              <a className="btn btn--primary btn--link" href={exportUrl("export.xlsx", month)} download>
                Export Excel
              </a>
              <a className="btn btn--link" href={exportUrl("summary.pdf", month)} download>
                PDF summary
              </a>
              <a className="btn btn--link" href={exportUrl("ca-pack.zip", month)} download>
                CA pack (.zip)
              </a>
            </div>
            <p className="small muted">The CA pack has the Excel workbook plus the original bill files.</p>
          </section>

          <section className="card" aria-labelledby="monthly-h">
            <h2 id="monthly-h">Month by month</h2>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Month</th>
                    <th scope="col" className="right">Bills</th>
                    <th scope="col" className="right">Spent</th>
                    <th scope="col" className="right">Fees</th>
                    <th scope="col" className="right">Tax</th>
                    <th scope="col" className="right">Change</th>
                  </tr>
                </thead>
                <tbody>
                  {data.monthly.map((m) => (
                    <tr key={m.month}>
                      <td>{monthLabel(m.month)}</td>
                      <td className="right">{m.bills}</td>
                      <td className="right nowrap">{inr(m.spent)}</td>
                      <td className="right nowrap">{inr(m.fees)}</td>
                      <td className="right nowrap">{inr(m.tax)}</td>
                      <td className="right nowrap">
                        {m.change === null ? "—" : `${m.change > 0 ? "▲" : m.change < 0 ? "▼" : ""} ${Math.abs(m.change)}%`}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <div className="two-col">
            <section className="card stack col-narrow" aria-labelledby="fees-h">
              <h2 id="fees-h">Where the fees went</h2>
              {feeRows.length === 0 ? (
                <p className="muted">No food-delivery fees in this period.</p>
              ) : (
                feeRows.map((r) => <FeeBar key={r.label} label={r.label} paise={r.paise} max={maxFee} />)
              )}
            </section>
            <section className="card col-wide" aria-labelledby="vendors-h">
              <h2 id="vendors-h">Top vendors</h2>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">Vendor</th>
                      <th scope="col" className="right">Bills</th>
                      <th scope="col" className="right">Total</th>
                      <th scope="col" className="right">Average</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.vendors.slice(0, 10).map((v) => (
                      <tr key={`${v.vendor}-${v.doc_type}`}>
                        <td>{v.vendor}</td>
                        <td className="right">{v.bills}</td>
                        <td className="right nowrap">{inr(v.total)}</td>
                        <td className="right nowrap">{inr(v.avg)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>

          <section className="card" aria-labelledby="gst-h">
            <h2 id="gst-h">GST summary (invoices)</h2>
            {data.gst_by_vendor.length === 0 ? (
              <p className="muted">No GST invoices in this period.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">Vendor</th>
                      <th scope="col">GSTIN</th>
                      <th scope="col" className="right">Taxable</th>
                      <th scope="col" className="right">CGST</th>
                      <th scope="col" className="right">SGST</th>
                      <th scope="col" className="right">IGST</th>
                      <th scope="col" className="right">Total GST</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.gst_by_vendor.map((g) => (
                      <tr key={g.vendor}>
                        <td>{g.vendor}</td>
                        <td className="nowrap small">{g.gstin ?? "—"}</td>
                        <td className="right nowrap">{inr(g.taxable)}</td>
                        <td className="right nowrap">{inr(g.cgst)}</td>
                        <td className="right nowrap">{inr(g.sgst)}</td>
                        <td className="right nowrap">{inr(g.igst)}</td>
                        <td className="right nowrap"><strong>{inr(g.gst)}</strong></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {data.gst_problems.length > 0 && (
            <section className="card stack" aria-labelledby="gstp-h">
              <h2 id="gstp-h">Bills with GST problems</h2>
              <p className="muted small">Ask these vendors to fix and reissue the invoice.</p>
              {data.gst_problems.map((p) => (
                <Link key={`${p.bill_id}-${p.rule_id}`} to={`/bills/${p.bill_id}`} className="issue issue--warning">
                  <span className="pill pill--warning">{p.status === "open" ? "Open" : "Resolved"}</span>
                  <span className="issue__text">
                    <strong>
                      {p.vendor}
                      {p.bill_no ? ` · ${p.bill_no}` : ""} · {niceDate(p.bill_date)}
                    </strong>
                    <span className="muted">{p.message}</span>
                  </span>
                </Link>
              ))}
            </section>
          )}
        </>
      )}
      <TaxNote>Confirm anything important with your CA.</TaxNote>
    </>
  );
}
