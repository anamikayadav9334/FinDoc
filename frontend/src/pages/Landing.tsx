const REPO = "https://github.com/anamikayadav9334/FinDoc";

/** Shown when the UI is opened without a FinDoc server behind it (e.g. the public
 * website). FinDoc itself runs on the user's own computer. */
export function LandingPage() {
  return (
    <div className="landing">
      <header className="landing__hero">
        <div className="brand-mark" aria-hidden="true">
          F
        </div>
        <h1>FinDoc</h1>
        <p className="landing__lead">
          A private bill and invoice checker that runs on your own computer. It reads GST invoices and bills (PDFs, scans
          and phone photos), checks every amount, GST rate, GSTIN and fee, and flags errors and duplicates.
        </p>
        <div className="button-row landing__cta">
          <a className="btn btn--primary btn--link" href={REPO}>
            Get FinDoc on GitHub
          </a>
          <a className="btn btn--link" href={`${REPO}#quick-start-docker`}>
            5-minute install guide
          </a>
        </div>
        <p className="small muted">Free and open source. No sign-up, no servers, no telemetry.</p>
      </header>

      <section className="landing__grid" aria-label="What FinDoc does">
        <div className="card">
          <h2>Checks every rupee</h2>
          <p className="muted">
            GST rates by bill date, CGST/SGST vs IGST, totals, discounts, GSTIN check digits, duplicates and fees added
            twice — each with a plain-English reason.
          </p>
        </div>
        <div className="card">
          <h2>Private by design</h2>
          <p className="muted">
            Bills stay on your computer. Names, phones and addresses are masked before any AI reads a bill, and real
            bills are never sent to a free AI service.
          </p>
        </div>
        <div className="card">
          <h2>Built for</h2>
          <p className="muted">
            Individuals checking delivery and other bills, shop owners reconciling purchase invoices, and chartered
            accountants reviewing client bills in bulk.
          </p>
        </div>
      </section>

      <section className="card landing__install" aria-labelledby="install-h">
        <h2 id="install-h">Run it on your computer</h2>
        <pre className="code">{`git clone ${REPO}.git && cd FinDoc
cp .env.example .env      # add a free API key for Demo mode
docker compose up         # then open http://localhost:8000`}</pre>
        <p className="small muted">
          Try it first with the included fake sample bills in Demo mode. For real bills, use a local model (fully
          private) or your own paid API key.
        </p>
      </section>

      <footer className="footer-note landing__foot">
        FinDoc is a checking tool, not tax advice. This page is a preview; the app itself runs locally.
      </footer>
    </div>
  );
}
