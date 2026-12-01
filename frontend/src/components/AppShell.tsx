import { Link, NavLink, Outlet } from "react-router-dom";
import type { AppStatus } from "../api";

const NAV = [
  { to: "/", label: "Dashboard" },
  { to: "/upload", label: "Upload bills" },
  { to: "/bills", label: "Bills & review" },
  { to: "/reports", label: "Reports" },
  { to: "/ask", label: "Ask FinDoc" },
  { to: "/settings", label: "Settings" },
];

function ModeBanner({ status }: { status: AppStatus | null }) {
  const isDemo = !status || status.mode === "demo";
  return (
    <div className={`banner ${isDemo ? "banner--demo" : "banner--real"}`} role="status">
      <span className="banner__mode">{status?.banner ?? "DEMO MODE"}</span>
      <span>{status?.data_goes ?? "Sample bills only. Fake data only."}</span>
      <Link className="banner__link" to="/settings">
        Change mode
      </Link>
    </div>
  );
}

export function AppShell({ status, error }: { status: AppStatus | null; error: string | null }) {
  const problems = status?.checks.filter((c) => c.result !== "pass") ?? [];
  return (
    <>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <ModeBanner status={status} />
      <div className="shell">
        <nav className="nav" aria-label="Main">
          <div className="nav__brand">
            <div className="brand-mark" aria-hidden="true">
              F
            </div>
            <div>
              <div>FinDoc</div>
              <div className="nav__version">Self-install · v{status?.version ?? "0.1"}</div>
            </div>
          </div>
          <ul className="nav__list">
            {NAV.map((item) => (
              <li key={item.to}>
                <NavLink to={item.to} end={item.to === "/"} className="nav__link">
                  {item.label}
                </NavLink>
              </li>
            ))}
          </ul>
          <div className="nav__stored">
            <strong>Stored on this computer</strong>
            <code>{status?.data_dir ?? "./findoc-data"}</code>
            <div>No telemetry · originals auto-deleted</div>
          </div>
        </nav>
        <main className="main" id="main">
          {error && (
            <div className="callout callout--warning" role="alert">
              Can't reach the FinDoc server: {error}
            </div>
          )}
          {problems.length > 0 && (
            <div className="callout callout--warning" role="alert">
              Startup checks need attention:
              <ul>
                {problems.map((c) => (
                  <li key={c.name}>
                    {c.result === "fail" ? "Problem" : "Warning"}: {c.message}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <Outlet context={{ status }} />
        </main>
      </div>
    </>
  );
}
