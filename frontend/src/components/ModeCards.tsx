import type { Mode } from "../api";

export const MODES: { id: Mode; kicker: string; title: string; body: string; cost: string; data: string }[] = [
  {
    id: "demo",
    kicker: "TRY IT",
    title: "Demo",
    body: "Use the 20 fake sample bills with a free AI key. Uploads are switched off.",
    cost: "Cost: ₹0",
    data: "Data: fake bills only",
  },
  {
    id: "private_real",
    kicker: "MOST PRIVATE",
    title: "Private real",
    body: "Your real bills, read by AI models running on this computer with Ollama.",
    cost: "Cost: ₹0 · needs about 16 GB RAM",
    data: "Data: nothing leaves this computer",
  },
  {
    id: "real_paid",
    kicker: "MOST ACCURATE",
    title: "Real + paid API",
    body: "Your real bills, with your own paid AI key for the hard steps.",
    cost: "Cost: about ₹0.4–0.6 per bill",
    data: "Data: masked text leaves the computer",
  },
];

/** Selectable mode cards (Setup and Settings). A radio group under the hood. */
export function ModeCards({
  value,
  recommended,
  onChange,
}: {
  value: Mode;
  recommended?: Mode;
  onChange: (m: Mode) => void;
}) {
  return (
    <div className="mode-cards" role="radiogroup" aria-label="Mode">
      {MODES.map((m) => (
        <label key={m.id} className={`mode-card ${value === m.id ? "mode-card--on" : ""}`}>
          <input
            type="radio"
            name="mode"
            value={m.id}
            checked={value === m.id}
            onChange={() => onChange(m.id)}
            className="visually-hidden"
          />
          {recommended === m.id ? (
            <span className="pill mode-card__badge">RECOMMENDED · {m.kicker}</span>
          ) : (
            <span className="mode-card__kicker">{m.kicker}</span>
          )}
          <span className="mode-card__title">{m.title}</span>
          <span className="mode-card__body">{m.body}</span>
          <span className="mode-card__meta">
            <span>{m.cost}</span>
            <span>{m.data}</span>
          </span>
        </label>
      ))}
    </div>
  );
}

export function PaidConfirm({ checked, onChange }: { checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <div className="callout callout--warning stack">
      <strong>Use a paid key only</strong>
      <span>
        Free AI tiers may use what you send to improve their products. FinDoc can't tell a free key from a paid one,
        so it needs your confirmation.
      </span>
      <label className="check-row">
        <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
        <span>This API key belongs to a paid, billed account.</span>
      </label>
    </div>
  );
}
