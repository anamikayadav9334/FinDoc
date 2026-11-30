import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import { useOutletContext } from "react-router-dom";
import {
  type ReadSummary,
  TERMINAL,
  deleteDocument,
  listDocuments,
  listSamples,
  processSample,
  uploadFiles,
  type AppStatus,
  type DocumentOut,
  type SampleOut,
} from "../api";
import { StatusPill } from "../components/StatusPill";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,.webp,.heic,application/pdf,image/*";
const POLL_MS = 1500;

function SampleLibrary({ onQueued }: { onQueued: () => void }) {
  const [samples, setSamples] = useState<SampleOut[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listSamples().then(setSamples).catch((e: Error) => setError(e.message));
  }, []);

  async function run(ids: string[]) {
    setError(null);
    for (const id of ids) {
      setBusy(id);
      try {
        await processSample(id);
      } catch (e) {
        setError((e as Error).message);
        break;
      }
    }
    setBusy(null);
    onQueued();
  }

  return (
    <section className="card stack" aria-labelledby="samples-h">
      <div className="row-between">
        <h2 id="samples-h">Sample bills</h2>
        <button
          type="button"
          className="btn btn--primary"
          disabled={busy !== null || samples.length === 0}
          onClick={() => run(samples.map((s) => s.id))}
        >
          Process all {samples.length}
        </button>
      </div>
      <p className="muted">Fake bills shipped with FinDoc. Some contain planted mistakes for FinDoc to find.</p>
      {error && <div className="callout callout--warning" role="alert">{error}</div>}
      {samples.length === 0 ? (
        <p className="muted">No sample bills found. Run <code>uv run python -m evals.generator samples</code>.</p>
      ) : (
        <ul className="sample-grid">
          {samples.map((s) => (
            <li key={s.id} className="sample">
              <div>
                <strong>{s.filename}</strong>
                <div className="muted small">
                  {s.doc_type === "food_delivery" ? "Food delivery bill" : "GST invoice"} ·{" "}
                  {s.render === "photo" ? "Phone photo" : s.render === "pdf_image" ? "Scanned PDF" : "PDF"}
                </div>
              </div>
              <button type="button" className="btn" disabled={busy !== null} onClick={() => run([s.id])}>
                {busy === s.id ? "Adding…" : "Process"}
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function DropZone({ onQueued }: { onQueued: () => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "info" | "warning"; lines: string[] } | null>(null);

  async function send(list: FileList | null) {
    const files = Array.from(list ?? []);
    if (files.length === 0) return;
    setBusy(true);
    setMessage(null);
    try {
      const result = await uploadFiles(files);
      const lines = [`${result.accepted.length} of ${files.length} file(s) added.`];
      result.rejected.forEach((r) => lines.push(`${r.filename}: ${r.reason}`));
      setMessage({ tone: result.rejected.length ? "warning" : "info", lines });
      onQueued();
    } catch (e) {
      setMessage({ tone: "warning", lines: [(e as Error).message] });
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    void send(e.dataTransfer.files);
  }

  return (
    <section className="stack" aria-label="Upload files">
      <label
        className={`dropzone ${dragging ? "dropzone--active" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <input
          ref={input}
          type="file"
          multiple
          accept={ACCEPT}
          className="visually-hidden"
          onChange={(e) => void send(e.target.files)}
          disabled={busy}
        />
        <strong>{busy ? "Uploading…" : "Drop bills here, or click to choose"}</strong>
        <span className="muted small">PDF, JPEG, PNG, WebP or HEIC · up to 20 MB each · up to 50 at once</span>
      </label>
      {message && (
        <div className={`callout callout--${message.tone}`} role="status">
          {message.lines.map((l, i) => (
            <div key={i}>{l}</div>
          ))}
        </div>
      )}
    </section>
  );
}

function readLabel(r: ReadSummary | null): string | null {
  if (!r) return null;
  if (r.hard_scan) return "Photo unclear, please check or retake";
  if (r.text_source === "pdf_text") return "Text read exactly from the PDF";
  const pct = r.ocr_confidence === null ? "" : ` · ${Math.round(r.ocr_confidence * 100)}% confidence`;
  return `Read from image${pct}`;
}

function sizeLabel(bytes: number) {
  return bytes < 1_048_576 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1_048_576).toFixed(1)} MB`;
}

function StatusTable({ docs, onDelete }: { docs: DocumentOut[]; onDelete: (id: number) => void }) {
  if (docs.length === 0) {
    return (
      <section className="card empty">
        <h2>Nothing added yet</h2>
        <p>Bills you add appear here with live status.</p>
      </section>
    );
  }
  return (
    <section className="card" aria-labelledby="status-h">
      <h2 id="status-h">Your bills</h2>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th scope="col">File</th>
              <th scope="col">Source</th>
              <th scope="col">Size</th>
              <th scope="col">Status</th>
              <th scope="col">
                <span className="visually-hidden">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.id}>
                <td>
                  <div className="filename">{d.filename}</div>
                  {d.status_reason && <div className="muted small">{d.status_reason}</div>}
                  {d.checks && d.checks.failed > 0 && (
                    <div className="small text-warning">
                      {d.checks.failed} possible error{d.checks.failed > 1 ? "s" : ""} found
                    </div>
                  )}
                  {readLabel(d.read) && (
                    <div className={`small ${d.read?.hard_scan ? "text-warning" : "muted"}`}>{readLabel(d.read)}</div>
                  )}
                </td>
                <td>{d.source === "sample" ? "Sample" : "Upload"}</td>
                <td className="nowrap">
                  {sizeLabel(d.size_bytes)}
                  {d.pages ? ` · ${d.pages} p` : ""}
                </td>
                <td>
                  <StatusPill status={d.status} />
                </td>
                <td className="right">
                  <button
                    type="button"
                    className="btn btn--ghost"
                    onClick={() => onDelete(d.id)}
                    aria-label={`Delete ${d.filename}`}
                  >
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function UploadPage() {
  const { status } = useOutletContext<{ status: AppStatus | null }>();
  const [docs, setDocs] = useState<DocumentOut[]>([]);
  const [error, setError] = useState<string | null>(null);
  const isDemo = !status || status.mode === "demo";

  const refresh = useCallback(() => {
    listDocuments()
      .then((d) => {
        setDocs(d);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(refresh, [refresh]);

  const busy = docs.some((d) => !TERMINAL.has(d.status));
  useEffect(() => {
    if (!busy) return;
    const t = window.setInterval(refresh, POLL_MS);
    return () => window.clearInterval(t);
  }, [busy, refresh]);

  async function onDelete(id: number) {
    const doc = docs.find((d) => d.id === id);
    if (!window.confirm(`Delete ${doc?.filename ?? "this bill"}? This removes the file and its data.`)) return;
    try {
      await deleteDocument(id);
    } catch (e) {
      setError((e as Error).message);
    }
    refresh();
  }

  return (
    <>
      <header className="page-header">
        <h1>Upload bills</h1>
        <p>Add food-delivery bills or GST invoices. Each one is checked in the background.</p>
      </header>
      {isDemo ? (
        <>
          <div className="callout callout--info">
            Uploads are off in Demo mode, so real bills never reach a free AI service. Try the sample bills below, or
            switch to a real-data mode in Settings.
          </div>
          <SampleLibrary onQueued={refresh} />
        </>
      ) : (
        <DropZone onQueued={refresh} />
      )}
      {error && (
        <div className="callout callout--warning" role="alert">
          {error}
        </div>
      )}
      <StatusTable docs={docs} onDelete={onDelete} />
    </>
  );
}
