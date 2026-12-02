import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  confirmBill,
  deleteDocument,
  getReview,
  listBills,
  recheck,
  retryAi,
  type Box,
  type CheckRow,
  type ReviewData,
} from "../api";
import { ResultPill, TaxNote } from "../components/Bits";
import { StatusPill } from "../components/StatusPill";
import {
  AMOUNTS,
  HEADER,
  LINE_COLS,
  LINES_KEY,
  RULE_FIELDS,
  emptyFields,
  fromDraft,
  mergeOnto,
  toDraft,
  type DocType,
  type Draft,
  type DraftError,
} from "../fields";
import { docTypeLabel, inr, niceDate } from "../format";

// ---------------------------------------------------------------- original bill + highlights

function BillViewer({ data, active }: { data: ReviewData; active: string[] }) {
  const [tab, setTab] = useState<"image" | "text">("image");
  const [pageNo, setPageNo] = useState(1);
  const page = data.pages.find((p) => p.page_no === pageNo) ?? data.pages[0];
  if (!page) {
    return (
      <section className="viewer card">
        <p className="muted">No pages were read from this file.</p>
      </section>
    );
  }
  const boxes: { key: string; box: Box }[] = [];
  for (const [key, list] of Object.entries(data.highlights)) {
    for (const b of list) if (b.page_no === page.page_no) boxes.push({ key, box: b });
  }
  const isActive = (key: string) => active.some((a) => key === a || key.startsWith(`${a}.`));
  return (
    <section aria-label="Original bill" className="viewer">
      <div className="row-between viewer__bar">
        <div role="tablist" aria-label="View" className="tabs">
          <button role="tab" aria-selected={tab === "image"} className="tab" onClick={() => setTab("image")}>
            Original
          </button>
          <button role="tab" aria-selected={tab === "text"} className="tab" onClick={() => setTab("text")}>
            What the AI saw
          </button>
        </div>
        {data.pages.length > 1 && (
          <label className="small">
            Page{" "}
            <select value={page.page_no} onChange={(e) => setPageNo(Number(e.target.value))}>
              {data.pages.map((p) => (
                <option key={p.page_no} value={p.page_no}>
                  {p.page_no}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {tab === "image" && page.has_image ? (
        <div className="viewer__page">
          <img
            src={`/api/documents/${data.document.id}/pages/${page.page_no}/image`}
            alt={`Page ${page.page_no} of ${data.document.filename}`}
          />
          <svg viewBox={`0 0 ${page.width} ${page.height}`} preserveAspectRatio="none" aria-hidden="true">
            {boxes.map(({ key, box }, i) => {
              const [x0, y0, x1, y1] = box.box;
              const on = isActive(key);
              return (
                <rect
                  key={`${key}-${i}`}
                  x={x0 - 4}
                  y={y0 - 3}
                  width={x1 - x0 + 8}
                  height={y1 - y0 + 6}
                  rx={4}
                  className={on ? "hl hl--active" : "hl"}
                />
              );
            })}
          </svg>
        </div>
      ) : (
        <pre className="viewer__text">{page.masked_text || "No text was read from this page."}</pre>
      )}
      <p className="small muted">
        {tab === "image"
          ? "Highlighted boxes show where each value was read. Hover a field or check to find it."
          : "Personal details were replaced by tags like [NAME_1] before any AI read this bill."}
        {page.hard_scan && " This page was hard to read; please check the values carefully."}
      </p>
    </section>
  );
}

// ---------------------------------------------------------------- fields (view + fix)

function FieldsCard({
  docType,
  draft,
  editing,
  confidence,
  threshold,
  errors,
  onChange,
  onFocusField,
}: {
  docType: DocType;
  draft: Draft;
  editing: boolean;
  confidence: Record<string, number>;
  threshold: number;
  errors: DraftError[];
  onChange: (d: Draft) => void;
  onFocusField: (keys: string[]) => void;
}) {
  const errorFor = (key: string) => errors.find((e) => e.key === key)?.message;
  const lk = LINES_KEY[docType];
  const lines = (draft[lk] as Record<string, string>[]) ?? [];

  const field = (f: { key: string; label: string; kind: string }) => {
    const conf = confidence[f.key];
    const unclear = conf !== undefined && conf < threshold;
    const id = `f-${f.key}`;
    const err = errorFor(f.key);
    const focus = { onFocus: () => onFocusField([f.key]), onMouseEnter: () => onFocusField([f.key]) };
    if (f.kind === "bool") {
      return (
        <div key={f.key} className="field field--check" {...focus}>
          <label htmlFor={id}>{f.label}</label>
          <input
            id={id}
            type="checkbox"
            disabled={!editing}
            checked={Boolean(draft[f.key])}
            onChange={(e) => onChange({ ...draft, [f.key]: e.target.checked })}
          />
        </div>
      );
    }
    const value = String(draft[f.key] ?? "");
    return (
      <div key={f.key} className={`field ${unclear ? "field--unclear" : ""}`} {...focus}>
        <label htmlFor={id}>
          {f.label}
          {unclear && <span className="pill pill--warning pill--tiny">Check</span>}
        </label>
        {editing ? (
          <input
            id={id}
            type={f.kind === "date" ? "date" : "text"}
            inputMode={f.kind === "money" || f.kind === "rate" ? "decimal" : undefined}
            value={value}
            aria-invalid={!!err}
            aria-describedby={err ? `${id}-err` : undefined}
            onChange={(e) => onChange({ ...draft, [f.key]: e.target.value })}
          />
        ) : (
          <output id={id} className="field__value">
            {f.kind === "money" ? (value ? `₹${value}` : "—") : f.kind === "date" ? niceDate(value) : value || "—"}
          </output>
        )}
        {err && (
          <span id={`${id}-err`} className="field__error">
            {err}
          </span>
        )}
      </div>
    );
  };

  const setLine = (i: number, key: string, v: string) => {
    const next = lines.map((ln, j) => (j === i ? { ...ln, [key]: v } : ln));
    onChange({ ...draft, [lk]: next });
  };

  return (
    <section className="card stack" aria-labelledby="fields-h">
      <h2 id="fields-h">Read from the bill</h2>
      <div className="fields-grid">{HEADER[docType].map(field)}</div>
      <h3 className="subhead">{docType === "food_delivery" ? "Items" : "Lines"}</h3>
      <div className="table-wrap">
        <table className="table table--compact">
          <thead>
            <tr>
              {LINE_COLS[docType].map((c) => (
                <th key={c.key} scope="col" className={c.kind === "text" ? "" : "right"}>
                  {c.label}
                </th>
              ))}
              {editing && (
                <th>
                  <span className="visually-hidden">Remove</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {lines.map((ln, i) => (
              <tr key={i} onMouseEnter={() => onFocusField([`${lk}.${i}`])}>
                {LINE_COLS[docType].map((c) => (
                  <td key={c.key} className={c.kind === "text" ? "" : "right"}>
                    {editing ? (
                      <input
                        aria-label={`Line ${i + 1} ${c.label}`}
                        className="cell-input"
                        value={ln[c.key] ?? ""}
                        onChange={(e) => setLine(i, c.key, e.target.value)}
                        onFocus={() => onFocusField([`${lk}.${i}`])}
                      />
                    ) : c.kind === "money" ? (
                      ln[c.key] ? `₹${ln[c.key]}` : "—"
                    ) : (
                      ln[c.key] || "—"
                    )}
                  </td>
                ))}
                {editing && (
                  <td>
                    <button
                      type="button"
                      className="btn btn--ghost btn--small"
                      aria-label={`Remove line ${i + 1}`}
                      onClick={() => onChange({ ...draft, [lk]: lines.filter((_, j) => j !== i) })}
                    >
                      Remove
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editing && (
        <button
          type="button"
          className="btn btn--small"
          onClick={() =>
            onChange({
              ...draft,
              [lk]: [...lines, Object.fromEntries(LINE_COLS[docType].map((c) => [c.key, c.key === "quantity" ? "1" : ""]))],
            })
          }
        >
          + Add line
        </button>
      )}
      {docType === "food_delivery" && (draft.extra_charges?.length ?? 0) > 0 && (
        <div className="small muted">
          Extra charges: {draft.extra_charges!.map((c) => `${c.label} ₹${c.amount}`).join(", ")}
        </div>
      )}
      <h3 className="subhead">Amounts</h3>
      <div className="fields-grid">{AMOUNTS[docType].map(field)}</div>
    </section>
  );
}

// ---------------------------------------------------------------- page

/** "GST on food looks like 18% instead of 5%: ₹66.94 more … check." -> [title, rest] */
function splitMessage(message: string): [string, string] {
  const m = message.match(/^(.+?)(?:: |\. )(.*)$/);
  return m ? [m[1], m[2].charAt(0).toUpperCase() + m[2].slice(1)] : [message, ""];
}

function titleOf(data: ReviewData, docType: DocType | null) {
  const f = data.fields;
  if (!f || !docType) return data.document.filename;
  if (docType === "food_delivery") return `${f.platform ?? "Food"} order · ${niceDate(String(f.bill_date))}`;
  return `${f.seller_name} · ${f.invoice_no ?? niceDate(String(f.invoice_date))}`;
}

export function ReviewPage() {
  const { id } = useParams();
  const docId = Number(id);
  const navigate = useNavigate();
  const [data, setData] = useState<ReviewData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [docType, setDocType] = useState<DocType | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [editing, setEditing] = useState(false);
  const [checks, setChecks] = useState<CheckRow[]>([]);
  const [dismissed, setDismissed] = useState<string[]>([]);
  const [errors, setErrors] = useState<DraftError[]>([]);
  const [active, setActive] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);

  const load = useCallback(() => {
    getReview(docId)
      .then((d) => {
        setData(d);
        const t = d.document.doc_type === "food_delivery" || d.document.doc_type === "gst_invoice" ? d.document.doc_type : null;
        setDocType(t);
        setDraft(t && d.fields ? toDraft(t, d.fields) : null);
        setChecks(d.checks);
        setDismissed(d.checks.filter((c) => c.dismissed).map((c) => c.rule_id));
        setEditing(d.document.status === "needs_manual" && (!d.fields || d.prefilled.length > 0));
        setErrors([]);
      })
      .catch((e: Error) => setError(e.message));
  }, [docId]);

  useEffect(load, [load]);

  // Manual entry: start from an empty form once the type is chosen.
  useEffect(() => {
    if (docType && !draft && data && !data.fields) setDraft(toDraft(docType, emptyFields(docType)));
  }, [docType, draft, data]);

  // Live re-check while fixing (debounced).
  useEffect(() => {
    if (!editing || !draft || !docType) return;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      const { fields, errors: errs } = fromDraft(docType, draft);
      setErrors(errs);
      if (errs.length) return;
      recheck(docId, { doc_type: docType, fields: mergeOnto(data?.fields ?? null, fields), dismissed })
        .then(setChecks)
        .catch((e: Error) => setErrors([{ key: "_", message: e.message }]));
    }, 450);
    return () => window.clearTimeout(timer.current);
  }, [draft, editing, docType, docId, dismissed]);

  const visibleChecks = useMemo(
    () => checks.map((c) => ({ ...c, dismissed: dismissed.includes(c.rule_id) })),
    [checks, dismissed],
  );
  const problems = visibleChecks.filter((c) => c.result === "fail" && !c.dismissed);
  const top = problems[0];

  if (error) return <div className="callout callout--warning" role="alert">{error}</div>;
  if (!data) return <p className="muted">Loading…</p>;

  const status = data.document.status;
  const reviewable = ["ready", "needs_review", "needs_manual", "confirmed"].includes(status);
  const page0 = data.pages[0];

  async function onConfirm() {
    if (!docType) return;
    let fields = undefined;
    if (editing || !data!.fields) {
      const parsed = fromDraft(docType, draft!);
      if (parsed.errors.length) {
        setErrors(parsed.errors);
        return;
      }
      fields = mergeOnto(data!.fields, parsed.fields);
    }
    setBusy(true);
    try {
      await confirmBill(docId, { doc_type: docType, fields, dismissed });
      const next = (await listBills({ status: "needs_review" })).find((b) => b.id !== docId);
      setSaved(next ? "Saved. Opening the next bill to check…" : "Saved. Nothing else needs checking.");
      window.setTimeout(() => navigate(next ? `/bills/${next.id}` : "/"), 900);
    } catch (e) {
      setErrors([{ key: "_", message: (e as Error).message }]);
    } finally {
      setBusy(false);
    }
  }

  async function onRetryAi() {
    setBusy(true);
    try {
      await retryAi(docId);
      setSaved("Sent to the AI again. This page updates when it's read.");
      window.setTimeout(load, 1500);
    } catch (e) {
      setErrors([{ key: "_", message: (e as Error).message }]);
    } finally {
      setBusy(false);
    }
  }

  async function onDelete() {
    if (!window.confirm(`Delete ${data!.document.filename}? This removes the file and everything read from it.`)) return;
    await deleteDocument(docId);
    navigate("/bills");
  }

  const readFrom = page0
    ? page0.text_source === "pdf_text"
      ? "read from PDF text"
      : `read from image${page0.ocr_confidence != null ? ` · ${Math.round(page0.ocr_confidence * 100)}% OCR confidence` : ""}`
    : "";

  return (
    <>
      <header className="row-between page-header--row">
        <div>
          <Link to="/bills" className="strong-link small">
            ← Back to bills
          </Link>
          <h1>{titleOf(data, docType)}</h1>
          <div className="muted small">
            {docTypeLabel(docType)} · {data.document.filename} {readFrom && `· ${readFrom}`}
            {data.document.is_synthetic && " · sample (fake) bill"}
          </div>
        </div>
        {problems.length > 0 ? (
          <span className="pill pill--warning pill--large">
            {problems.length} problem{problems.length > 1 ? "s" : ""} found
          </span>
        ) : (
          <StatusPill status={status} />
        )}
      </header>

      {!reviewable && (
        <div className="callout callout--info">
          This bill is still being processed ({status.replace(/_/g, " ")}). This page updates when it's ready.
        </div>
      )}
      {saved && (
        <div className="callout callout--info" role="status">
          {saved}
        </div>
      )}

      <div className="review">
        <BillViewer data={data} active={active} />

        <section aria-label="Check results" className="review__side stack">
          {top && (
            <div
              className="problem-card"
              onMouseEnter={() => setActive(RULE_FIELDS[top.rule_id] ?? [])}
            >
              <div className="problem-card__kicker">
                {top.overcharge_paise ? `Possible overcharge · ${inr(top.overcharge_paise)}` : "Possible error"}
              </div>
              <div className="problem-card__title">{splitMessage(top.message)[0]}</div>
              {splitMessage(top.message)[1] && <div className="problem-card__body">{splitMessage(top.message)[1]}</div>}
              <div className="button-row">
                <button type="button" className="btn btn--small" onClick={() => setDismissed([...dismissed, top.rule_id])}>
                  Not a problem
                </button>
              </div>
            </div>
          )}

          {status === "needs_manual" && data.prefilled.length > 0 && (
            <div className="callout callout--warning" role="status">
              <strong>Pre-filled without AI: please check.</strong> {data.document.status_reason} Fields marked{" "}
              <span className="pill pill--warning pill--tiny">Check</span> were read from the bill text; blank ones
              weren't found. Compare each with the original, then confirm.
              {data.prefill_warning && <div style={{ marginTop: 8 }}>{data.prefill_warning}</div>}
            </div>
          )}

          {status === "needs_manual" && !data.fields && (
            <div className="callout callout--warning">
              {data.document.status_reason || "Couldn't read this bill automatically."} Type the key fields below.
              <div className="button-row" style={{ marginTop: 8 }} role="group" aria-label="Bill type">
                {(["food_delivery", "gst_invoice"] as DocType[]).map((t) => (
                  <button
                    key={t}
                    type="button"
                    className={`btn btn--small ${docType === t ? "btn--primary" : ""}`}
                    aria-pressed={docType === t}
                    onClick={() => {
                      setDocType(t);
                      setDraft(toDraft(t, emptyFields(t)));
                      setEditing(true);
                    }}
                  >
                    {docTypeLabel(t)}
                  </button>
                ))}
              </div>
            </div>
          )}

          {visibleChecks.length > 0 && (
            <div className="card stack" aria-labelledby="checks-h">
              <h2 id="checks-h">Checks{editing && <span className="muted small"> · updating as you fix</span>}</h2>
              <ul className="checks">
                {visibleChecks.map((c) => (
                  <li
                    key={c.rule_id}
                    className="checks__row"
                    onMouseEnter={() => setActive(RULE_FIELDS[c.rule_id] ?? [])}
                  >
                    <ResultPill check={c} />
                    <span>{c.message}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {docType && draft && (
            <FieldsCard
              docType={docType}
              draft={draft}
              editing={editing}
              confidence={data.confidence}
              threshold={data.review_confidence}
              errors={errors}
              onChange={setDraft}
              onFocusField={setActive}
            />
          )}

          {errors.some((e) => e.key === "_") && (
            <div className="callout callout--warning" role="alert">
              {errors.find((e) => e.key === "_")!.message}
            </div>
          )}

          {reviewable && docType && (
            <div className="button-row">
              <button type="button" className="btn btn--primary" disabled={busy} onClick={onConfirm}>
                {status === "confirmed" ? "Save changes" : "Confirm & save"}
              </button>
              {!editing ? (
                <button type="button" className="btn" onClick={() => setEditing(true)}>
                  Fix fields
                </button>
              ) : data.fields ? (
                <button type="button" className="btn" onClick={load}>
                  Cancel changes
                </button>
              ) : null}
              {status === "needs_manual" && (
                <button type="button" className="btn" disabled={busy} onClick={onRetryAi}>
                  Try the AI again
                </button>
              )}
              <button type="button" className="btn btn--danger" onClick={onDelete}>
                Delete bill
              </button>
            </div>
          )}
          {!docType && reviewable && (
            <div className="button-row">
              {status === "needs_manual" && (
                <button type="button" className="btn" disabled={busy} onClick={onRetryAi}>
                  Try the AI again
                </button>
              )}
              <button type="button" className="btn btn--danger" onClick={onDelete}>
                Delete bill
              </button>
            </div>
          )}
          <TaxNote>Your fixes are saved to make future checks better.</TaxNote>
        </section>
      </div>
    </>
  );
}
