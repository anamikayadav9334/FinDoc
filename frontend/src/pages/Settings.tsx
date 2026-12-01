import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  backupNow,
  deleteEverything,
  getSettings,
  lockNow,
  removePin,
  restoreBackup,
  saveSettings,
  setPin,
  testAi,
  type Mode,
  type SettingsView,
} from "../api";
import { StatCard } from "../components/Bits";
import { ModeCards, PaidConfirm } from "../components/ModeCards";
import { inr } from "../format";

const RETENTION = [
  [90, "90 days"],
  [30, "30 days"],
  [7, "7 days"],
  [0, "Right after I confirm"],
] as const;

function size(bytes: number) {
  return bytes > 1_073_741_824 ? `${(bytes / 1_073_741_824).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1_048_576))} MB`;
}

export function SettingsPage({ onChanged }: { onChanged: () => void }) {
  const [s, setS] = useState<SettingsView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("demo");
  const [paid, setPaid] = useState(false);
  const [cap, setCap] = useState("");
  const [ai, setAi] = useState<string | null>(null);
  const [pinForm, setPinForm] = useState({ current: "", next: "", again: "" });
  const [del, setDel] = useState({ open: false, typed: "", pin: "" });

  const load = () =>
    getSettings()
      .then((v) => {
        setS(v);
        setMode(v.mode);
        setCap(String(v.monthly_spend_cap_inr));
      })
      .catch((e: Error) => setError(e.message));
  useEffect(() => {
    void load();
  }, []);

  async function act(fn: () => Promise<unknown>, done?: string) {
    setError(null);
    setNote(null);
    try {
      await fn();
      if (done) setNote(done);
      await load();
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (!s) return error ? <div className="callout callout--warning">{error}</div> : <p className="muted">Loading…</p>;
  const modeChanged = mode !== s.mode;

  return (
    <>
      <header className="page-header">
        <h1>Settings</h1>
      </header>
      {error && (
        <div className="callout callout--warning" role="alert">
          {error}
        </div>
      )}
      {note && (
        <div className="callout callout--info" role="status">
          {note}
        </div>
      )}

      <section className="card stack" aria-labelledby="mode-h">
        <h2 id="mode-h">Mode</h2>
        <ModeCards value={mode} onChange={setMode} />
        {mode === "real_paid" && !s.paid_confirmed_at && <PaidConfirm checked={paid} onChange={setPaid} />}
        {mode === "real_paid" && s.paid_confirmed_at && (
          <p className="small muted">Paid key confirmed on {new Date(s.paid_confirmed_at).toLocaleString("en-IN")}.</p>
        )}
        {modeChanged && (
          <div className="button-row">
            <button
              type="button"
              className="btn btn--primary"
              disabled={mode === "real_paid" && !s.paid_confirmed_at && !paid}
              onClick={() => act(() => saveSettings({ mode, paid_confirmed: paid }), "Mode changed.")}
            >
              Switch mode
            </button>
          </div>
        )}
      </section>

      <section className="card stack" aria-labelledby="ai-h">
        <h2 id="ai-h">AI models</h2>
        {s.providers.map((p) => (
          <div key={p.tier} className="row-between provider">
            <span>
              <strong>{p.local ? "Local (Ollama)" : "Hosted"}</strong> · {p.model}
              <span className="muted small"> · tier {p.tier} · {p.policy.replace("_", " ")}</span>
            </span>
            <span className={`pill ${p.ready ? "pill--success" : "pill--warning"}`}>
              {p.ready ? "✓ Ready" : p.local ? "Not running" : "No key"}
            </span>
          </div>
        ))}
        <p className="small muted">API keys are read from <code>.env</code> on this computer and never shown or stored in the database.</p>
        <div className="button-row">
          <button type="button" className="btn" onClick={() => act(async () => setAi(`✓ ${(await testAi()).model} answered.`)).catch(() => undefined)}>
            Test connection
          </button>
          {ai && <span role="status" className="small">{ai}</span>}
        </div>
        <div className="inline-field">
          <label htmlFor="cap">Monthly spend cap (paid key), ₹</label>
          <input id="cap" inputMode="numeric" value={cap} onChange={(e) => setCap(e.target.value)} />
          <button type="button" className="btn btn--small" onClick={() => act(() => saveSettings({ monthly_spend_cap_inr: Number(cap) || 0 }), "Spend cap saved.")}>
            Save
          </button>
        </div>
      </section>

      <section className="card stack" aria-labelledby="privacy-h">
        <h2 id="privacy-h">Privacy</h2>
        <div className="inline-field">
          <label htmlFor="ret">Delete original files after</label>
          <select id="ret" value={s.retention_days} onChange={(e) => act(() => saveSettings({ retention_days: Number(e.target.value) }), "Saved.")}>
            {RETENTION.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
            {!RETENTION.some(([v]) => v === s.retention_days) && <option value={s.retention_days}>{s.retention_days} days</option>}
          </select>
        </div>
        <div className="inline-field">
          <label htmlFor="state">Home state (for GST checks)</label>
          <select id="state" value={s.home_state} onChange={(e) => act(() => saveSettings({ home_state: e.target.value }), "Saved.")}>
            {s.states.map((st) => (
              <option key={st.code} value={st.code}>
                {st.name} ({st.code})
              </option>
            ))}
          </select>
        </div>
        <div className="stack pin-box">
          <strong>PIN lock {s.pin_set ? `· on, locks after ${s.idle_lock_minutes} min idle` : "· off"}</strong>
          <div className="fields-grid">
            {s.pin_set && (
              <div className="field">
                <label htmlFor="pin-cur">Current PIN</label>
                <input id="pin-cur" type="password" autoComplete="current-password" value={pinForm.current} onChange={(e) => setPinForm({ ...pinForm, current: e.target.value })} />
              </div>
            )}
            <div className="field">
              <label htmlFor="pin-new">{s.pin_set ? "New PIN" : "PIN"}</label>
              <input id="pin-new" type="password" autoComplete="new-password" value={pinForm.next} onChange={(e) => setPinForm({ ...pinForm, next: e.target.value })} />
            </div>
            <div className="field">
              <label htmlFor="pin-again">Type it again</label>
              <input id="pin-again" type="password" autoComplete="new-password" value={pinForm.again} onChange={(e) => setPinForm({ ...pinForm, again: e.target.value })} />
            </div>
          </div>
          <div className="button-row">
            <button
              type="button"
              className="btn btn--small"
              disabled={pinForm.next.length < 4 || pinForm.next !== pinForm.again}
              onClick={() => act(() => setPin(pinForm.next, s.pin_set ? pinForm.current : undefined), s.pin_set ? "PIN changed." : "PIN set.").then(() => setPinForm({ current: "", next: "", again: "" }))}
            >
              {s.pin_set ? "Change PIN" : "Set PIN"}
            </button>
            {s.pin_set && (
              <>
                <button type="button" className="btn btn--small" disabled={!pinForm.current} onClick={() => act(() => removePin(pinForm.current), "PIN removed.")}>
                  Remove PIN
                </button>
                <button type="button" className="btn btn--small" onClick={() => act(() => lockNow())}>
                  Lock now
                </button>
              </>
            )}
          </div>
        </div>
        <p className="small muted">
          Network: FinDoc listens on {s.bind === "127.0.0.1" ? "this computer only (127.0.0.1)" : `${s.bind} (LAN, PIN required)`}. No telemetry is sent.
        </p>
      </section>

      <section aria-label="Usage" className="stat-row">
        <StatCard label="Paid AI spend this month" value={inr(s.usage.paid_spend_paise)} note={`Cap ₹${s.monthly_spend_cap_inr}`} />
        <StatCard label="Bills read by local AI" value={String(s.usage.local_calls)} note={`${s.usage.cache_hits} answers reused from cache`} />
        <StatCard label="GST rules version" value={s.rules.food_delivery ?? "—"} note={`Invoices: ${s.rules.gst_invoice ?? "—"}`} />
      </section>

      <section className="card stack" aria-labelledby="data-h">
        <h2 id="data-h">Your data</h2>
        <p className="muted">
          Everything is stored in <code>{s.data_dir}</code> on this computer ({size(s.data_size_bytes)}).
        </p>
        <div className="button-row">
          <a className="btn btn--link" href="/api/data/export.zip" download>
            Export all (Excel + JSON)
          </a>
          <button type="button" className="btn" onClick={() => act(() => backupNow(), "Backup saved.")}>
            Back up now
          </button>
          <Link className="btn btn--link" to="/setup">
            Run setup again
          </Link>
          <button type="button" className="btn btn--danger" onClick={() => setDel({ open: true, typed: "", pin: "" })}>
            Delete everything
          </button>
        </div>
        {s.backups.length > 0 && (
          <details className="sql">
            <summary>Restore a backup ({s.backups.length} kept, newest first)</summary>
            <ul className="backup-list">
              {s.backups.map((b) => (
                <li key={b.name} className="row-between">
                  <span className="small">{b.name.replace("findoc-", "").replace(".db", "")}</span>
                  <button type="button" className="btn btn--small" onClick={() => act(async () => setNote((await restoreBackup(b.name)).message))}>
                    Restore
                  </button>
                </li>
              ))}
            </ul>
          </details>
        )}
        {del.open && (
          <div className="callout callout--warning stack" role="alertdialog" aria-labelledby="del-h">
            <strong id="del-h">Delete everything?</strong>
            <span>
              This permanently removes every bill, file, result, backup and log, and switches to a new encryption key.
              It can't be undone.
            </span>
            <div className="fields-grid">
              <div className="field">
                <label htmlFor="del-typed">Type DELETE to confirm</label>
                <input id="del-typed" value={del.typed} onChange={(e) => setDel({ ...del, typed: e.target.value })} />
              </div>
              {s.pin_set && (
                <div className="field">
                  <label htmlFor="del-pin">Your PIN</label>
                  <input id="del-pin" type="password" value={del.pin} onChange={(e) => setDel({ ...del, pin: e.target.value })} />
                </div>
              )}
            </div>
            <div className="button-row">
              <button type="button" className="btn" onClick={() => setDel({ open: false, typed: "", pin: "" })}>
                Cancel
              </button>
              <button
                type="button"
                className="btn btn--danger"
                disabled={del.typed !== "DELETE" || (s.pin_set && !del.pin)}
                onClick={() => act(() => deleteEverything(del.pin), "Everything was deleted.").then(() => setDel({ open: false, typed: "", pin: "" }))}
              >
                Delete everything
              </button>
            </div>
          </div>
        )}
      </section>
    </>
  );
}
