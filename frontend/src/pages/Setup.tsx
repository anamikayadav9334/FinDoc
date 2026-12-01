import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  listSamples,
  processSample,
  saveSettings,
  setPin,
  setupCheck,
  setupComplete,
  testAi,
  type Mode,
  type SetupCheck,
} from "../api";
import { ModeCards, PaidConfirm } from "../components/ModeCards";

const STEPS = ["Welcome", "Choose mode", "Connect AI", "PIN (optional)", "Privacy summary"];

export function SetupPage({ onDone }: { onDone: () => Promise<void> }) {
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [check, setCheck] = useState<SetupCheck | null>(null);
  const [mode, setMode] = useState<Mode>("demo");
  const [paid, setPaid] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [ai, setAi] = useState<{ ok: boolean; text: string } | null>(null);
  const [pin, setPinValue] = useState("");
  const [pin2, setPin2] = useState("");
  const [pinDone, setPinDone] = useState(false);

  useEffect(() => {
    setupCheck()
      .then((c) => {
        setCheck(c);
        setMode(c.recommended);
        setPinDone(c.pin_set);
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const next = () => setStep((s) => Math.min(s + 1, STEPS.length - 1));
  const back = () => setStep((s) => Math.max(s - 1, 0));

  async function chooseMode() {
    await run(async () => {
      await saveSettings({ mode, paid_confirmed: paid });
      setAi(null);
      next();
    });
  }

  async function test() {
    await run(async () => {
      try {
        const r = await testAi();
        setAi({ ok: true, text: `Connected: ${r.model} answered.` });
      } catch (e) {
        setAi({ ok: false, text: (e as Error).message });
      }
    });
  }

  async function savePin() {
    if (pin !== pin2) {
      setError("The two PINs don't match.");
      return;
    }
    await run(async () => {
      await setPin(pin);
      setPinDone(true);
      setPinValue("");
      setPin2("");
      next();
    });
  }

  async function finish(trySample: boolean) {
    await run(async () => {
      await setupComplete(mode, paid);
      if (trySample) {
        const first = (await listSamples())[0];
        if (first) await processSample(first.id);
      }
      await onDone(); // status must say "setup done" before leaving, or we'd be sent back
      navigate(trySample ? "/upload" : "/");
    });
  }

  return (
    <div className="setup">
      <div className="setup__brand">
        <div className="brand-mark" aria-hidden="true">
          F
        </div>
        <span>FinDoc setup</span>
      </div>
      <ol className="stepper" aria-label="Setup steps">
        {STEPS.map((label, i) => (
          <li key={label} className={i < step ? "stepper__done" : i === step ? "stepper__now" : ""} aria-current={i === step ? "step" : undefined}>
            {i + 1} {label}
            {i < step ? " ✓" : ""}
          </li>
        ))}
      </ol>

      <section className="card setup__card stack">
        {error && (
          <div className="callout callout--warning" role="alert">
            {error}
          </div>
        )}

        {step === 0 && (
          <>
            <h1>Welcome to FinDoc</h1>
            <ul className="setup__list">
              <li>Reads your food-delivery bills and GST invoices (PDFs, scans, photos).</li>
              <li>Checks every amount, GST rate, GSTIN and fee, and flags possible errors and duplicates.</li>
              <li>Runs on this computer. Your bills and database never leave it.</li>
            </ul>
          </>
        )}

        {step === 1 && (
          <>
            <div>
              <h1>How should FinDoc use AI?</h1>
              <p className="muted">You can change this any time in Settings. Your bills and database always stay on this computer.</p>
            </div>
            {check && (
              <div className="check-box">
                <strong>We checked this computer:</strong> <span>{check.ram_gb} GB RAM</span> ·{" "}
                <span>{check.ollama ? "Ollama found" : "Ollama not running"}</span> ·{" "}
                <span>{check.api_key ? `${check.api_key} API key found` : "no API key in .env"}</span>
                <div className="small muted">{check.why}</div>
              </div>
            )}
            <ModeCards value={mode} recommended={check?.recommended} onChange={setMode} />
            {mode === "real_paid" && <PaidConfirm checked={paid} onChange={setPaid} />}
            <div className="callout callout--info">In every real mode, names, phone numbers, emails and addresses are hidden before any AI step.</div>
          </>
        )}

        {step === 2 && (
          <>
            <h1>Connect AI</h1>
            <p className="muted">
              {mode === "private_real"
                ? "Private mode uses Ollama on this computer. Start Ollama, then test the connection."
                : "FinDoc sends a tiny fake bill to check that your AI key works."}
            </p>
            <div className="button-row">
              <button type="button" className="btn" onClick={test} disabled={busy}>
                {busy ? "Testing…" : "Test the connection"}
              </button>
            </div>
            {ai && (
              <div className={`callout ${ai.ok ? "callout--info" : "callout--warning"}`} role="status">
                {ai.ok ? "✓ " : "✗ "}
                {ai.text}
                {!ai.ok && <div className="small">You can continue and fix this later in Settings.</div>}
              </div>
            )}
          </>
        )}

        {step === 3 && (
          <>
            <h1>Add a PIN (optional)</h1>
            <p className="muted">
              Useful on a shared computer. With a PIN, FinDoc locks after 15 minutes idle and your personal details
              can't be read without it. If you forget it, you'll need to delete everything and start again.
            </p>
            {pinDone ? (
              <div className="callout callout--info">✓ PIN is set.</div>
            ) : (
              <div className="fields-grid">
                <div className="field">
                  <label htmlFor="pin1">New PIN</label>
                  <input id="pin1" type="password" inputMode="numeric" autoComplete="new-password" value={pin} onChange={(e) => setPinValue(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="pin2">Type it again</label>
                  <input id="pin2" type="password" inputMode="numeric" autoComplete="new-password" value={pin2} onChange={(e) => setPin2(e.target.value)} />
                </div>
              </div>
            )}
          </>
        )}

        {step === 4 && (
          <>
            <h1>Your privacy</h1>
            <ul className="setup__list">
              <li>
                <strong>Stored:</strong> bills, results and settings in <code>{check?.data_dir ?? "./findoc-data"}</code> on this computer.
              </li>
              <li>
                <strong>Personal details</strong> (names, phones, emails, addresses) are hidden before any AI step and kept encrypted.
              </li>
              <li>
                <strong>Leaves this computer:</strong>{" "}
                {mode === "private_real"
                  ? "nothing."
                  : mode === "real_paid"
                    ? "masked bill text, to your paid AI provider."
                    : "only the fake sample bills, to your AI provider."}
              </li>
              <li>
                <strong>Delete:</strong> any bill from its page, or everything from Settings. Originals are auto-deleted after 90 days.
              </li>
            </ul>
          </>
        )}

        <div className="setup__nav">
          <button type="button" className="btn" onClick={back} disabled={step === 0 || busy}>
            Back
          </button>
          {step === 0 && (
            <button type="button" className="btn btn--primary" onClick={next}>
              Get started
            </button>
          )}
          {step === 1 && (
            <button type="button" className="btn btn--primary" onClick={chooseMode} disabled={busy || (mode === "real_paid" && !paid)}>
              Continue
            </button>
          )}
          {step === 2 && (
            <button type="button" className="btn btn--primary" onClick={next}>
              Continue
            </button>
          )}
          {step === 3 && (
            <span className="button-row">
              {!pinDone && (
                <button type="button" className="btn" onClick={next}>
                  Skip
                </button>
              )}
              <button type="button" className="btn btn--primary" onClick={pinDone ? next : savePin} disabled={busy || (!pinDone && pin.length < 4)}>
                {pinDone ? "Continue" : "Set PIN"}
              </button>
            </span>
          )}
          {step === 4 && (
            <span className="button-row">
              {mode === "demo" && (
                <button type="button" className="btn btn--primary" onClick={() => finish(true)} disabled={busy}>
                  Try a sample bill
                </button>
              )}
              <button type="button" className={`btn ${mode === "demo" ? "" : "btn--primary"}`} onClick={() => finish(false)} disabled={busy}>
                Finish
              </button>
            </span>
          )}
        </div>
      </section>
    </div>
  );
}
