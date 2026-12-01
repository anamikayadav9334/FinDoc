import { useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { askQuestion, sendFeedback, type AskAnswer } from "../api";

const SUGGESTIONS = [
  "How much did I spend on food this month?",
  "Which bills had overcharges?",
  "Top 5 vendors by spend",
  "How much GST did I pay last month?",
];

type Turn = { question: string; answer: AskAnswer | null; error?: string; feedback?: "helpful" | "wrong" };

/** **bold** markers in the headline -> <strong>, nothing else is interpreted. */
function Headline({ text }: { text: string }) {
  const parts = text.split(/\*\*(.+?)\*\*/g);
  return <div className="answer__headline">{parts.map((p, i) => (i % 2 ? <strong key={i}>{p}</strong> : p))}</div>;
}

export function AskPage() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const beta = turns.some((t) => t.answer?.beta);

  async function ask(q: string) {
    const text = q.trim();
    if (!text || busy) return;
    setBusy(true);
    setQuestion("");
    setTurns((t) => [...t, { question: text, answer: null }]);
    try {
      const answer = await askQuestion(text);
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, answer } : x)));
    } catch (e) {
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, error: (e as Error).message } : x)));
    } finally {
      setBusy(false);
      input.current?.focus();
    }
  }

  async function feedback(index: number, value: "helpful" | "wrong") {
    const turn = turns[index];
    if (!turn.answer) return;
    await sendFeedback(turn.answer.id, value);
    setTurns((t) => t.map((x, i) => (i === index ? { ...x, feedback: value } : x)));
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void ask(question);
  }

  return (
    <div className="ask">
      <header className="row-between">
        <h1>Ask FinDoc</h1>
        {beta && <span className="pill pill--neutral">Local AI · beta</span>}
      </header>
      <p className="muted">Answers come only from bills you have confirmed. Every number is taken from your data, not guessed.</p>

      <div className="chips" role="group" aria-label="Example questions">
        {SUGGESTIONS.map((s) => (
          <button key={s} type="button" className="chip" disabled={busy} onClick={() => void ask(s)}>
            {s}
          </button>
        ))}
      </div>

      <section aria-label="Conversation" className="card stack">
        {turns.length === 0 && <p className="muted">Ask about your spending, fees, GST, vendors or problems found.</p>}
        {turns.map((t, i) => (
          <div key={i} className="stack">
            <div className="bubble">{t.question}</div>
            {t.error ? (
              <div className="callout callout--warning" role="alert">{t.error}</div>
            ) : !t.answer ? (
              <p className="muted" aria-live="polite">Working it out…</p>
            ) : (
              <div className="answer stack" aria-live="polite">
                <Headline text={t.answer.headline} />
                {t.answer.status === "failed" && (
                  <p className="small">
                    <Link to="/reports">Open Reports</Link>
                  </p>
                )}
                {t.answer.rows.length > 0 && (
                  <div className="table-wrap answer__table">
                    <table className="table table--compact">
                      <thead>
                        <tr>
                          {t.answer.columns.map((c) => (
                            <th key={c} scope="col">{c}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {t.answer.rows.map((r, j) => (
                          <tr key={j}>
                            {r.map((cell, k) => (
                              <td key={k} className={/^[₹\d.,-]+$/.test(cell.replace(/\s/g, "")) ? "right nowrap" : ""}>
                                {cell}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {t.answer.sql && (
                  <details className="sql">
                    <summary>Show the query used (read-only)</summary>
                    <pre className="code">{t.answer.sql}</pre>
                    {t.answer.resolved && t.answer.resolved !== t.question && (
                      <p className="small muted">Dates understood as: {t.answer.resolved}</p>
                    )}
                  </details>
                )}
                {t.answer.route === "data" && t.answer.status === "answered" && (
                  <div className="row-between small muted">
                    <span>From {t.answer.confirmed_bills} confirmed bills</span>
                    {t.feedback ? (
                      <span role="status">Thanks, noted as {t.feedback === "helpful" ? "helpful" : "a wrong answer"}.</span>
                    ) : (
                      <span className="button-row">
                        <button type="button" className="btn btn--small" onClick={() => void feedback(i, "helpful")}>
                          Helpful
                        </button>
                        <button type="button" className="btn btn--small" onClick={() => void feedback(i, "wrong")}>
                          Wrong answer
                        </button>
                      </span>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        ))}
        <form className="ask__form" onSubmit={onSubmit}>
          <label htmlFor="ask-input" className="visually-hidden">
            Ask a question about your bills
          </label>
          <input
            id="ask-input"
            ref={input}
            value={question}
            maxLength={500}
            placeholder="Ask about your bills, fees or GST…"
            onChange={(e) => setQuestion(e.target.value)}
          />
          <button type="submit" className="btn btn--primary" disabled={busy || !question.trim()}>
            Ask
          </button>
        </form>
      </section>
      <p className="footer-note">Can't answer reliably? FinDoc will say so and point you to Reports, instead of guessing.</p>
    </div>
  );
}
