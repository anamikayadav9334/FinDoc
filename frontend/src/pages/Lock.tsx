import { useState, type FormEvent } from "react";
import { unlock } from "../api";

export function LockScreen({ onUnlocked }: { onUnlocked: () => void }) {
  const [pin, setPin] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await unlock(pin);
      setPin("");
      onUnlocked();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="lock">
      <form className="card lock__card stack" onSubmit={submit}>
        <div className="brand-mark" aria-hidden="true">
          F
        </div>
        <h1>FinDoc is locked</h1>
        <p className="muted">Enter your PIN. FinDoc locks after 15 minutes without use so others on this computer can't see your bills.</p>
        <label htmlFor="unlock-pin" className="visually-hidden">
          PIN
        </label>
        <input
          id="unlock-pin"
          type="password"
          inputMode="numeric"
          autoComplete="current-password"
          autoFocus
          value={pin}
          onChange={(e) => setPin(e.target.value)}
          placeholder="PIN"
        />
        {error && (
          <div className="callout callout--warning" role="alert">
            {error}
          </div>
        )}
        <button type="submit" className="btn btn--primary" disabled={busy || !pin}>
          {busy ? "Checking…" : "Unlock"}
        </button>
        <p className="small muted">Forgot it? Without the PIN your data can't be read. To start over, delete the findoc-data folder.</p>
      </form>
    </div>
  );
}
