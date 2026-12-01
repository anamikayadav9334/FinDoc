import { StrictMode, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import "./theme.css";
import "./app.css";
import { fetchStatus, type AppStatus } from "./api";
import { AppShell } from "./components/AppShell";
import { Placeholder } from "./pages/Placeholder";
import { AskPage } from "./pages/Ask";
import { BillsPage } from "./pages/Bills";
import { DashboardPage } from "./pages/Dashboard";
import { LandingPage } from "./pages/Landing";
import { LockScreen } from "./pages/Lock";
import { ReportsPage } from "./pages/Reports";
import { ReviewPage } from "./pages/Review";
import { SettingsPage } from "./pages/Settings";
import { SetupPage } from "./pages/Setup";
import { UploadPage } from "./pages/Upload";

/** True when opened from the internet rather than this computer or the home network. */
function isPublicHost() {
  const h = window.location.hostname;
  return !(h === "localhost" || h === "127.0.0.1" || h === "[::1]" || /^(10|192\.168|172\.(1[6-9]|2\d|3[01]))\./.test(h) || h.endsWith(".local"));
}

/** First run goes to Setup (unless already there). */
function NeedsSetup({ status, children }: { status: AppStatus | null; children: JSX.Element }) {
  const location = useLocation();
  if (status && !status.setup_done && location.pathname !== "/setup") return <Navigate to="/setup" replace />;
  return children;
}

function App() {
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    return fetchStatus()
      .then((s) => {
        setStatus(s);
        setError(null);
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  useEffect(() => {
    refresh();
    // Any request that comes back "locked" (e.g. after the idle auto-lock) shows the lock screen.
    window.addEventListener("findoc:locked", refresh);
    return () => window.removeEventListener("findoc:locked", refresh);
  }, [refresh]);

  const previewLanding = new URLSearchParams(window.location.search).has("landing");
  if (previewLanding || (error && isPublicHost())) return <LandingPage />;
  if (status?.locked) return <LockScreen onUnlocked={refresh} />;

  return (
    <BrowserRouter>
      <Routes>
        <Route path="setup" element={<SetupPage onDone={refresh} />} />
        <Route element={<NeedsSetup status={status}><AppShell status={status} error={error} /></NeedsSetup>}>
          <Route index element={<DashboardPage />} />
          <Route path="upload" element={<UploadPage />} />
          <Route path="bills" element={<BillsPage />} />
          <Route path="bills/:id" element={<ReviewPage />} />
          <Route path="reports" element={<ReportsPage />} />
          <Route path="ask" element={<AskPage />} />
          <Route path="settings" element={<SettingsPage onChanged={refresh} />} />
          <Route
            path="*"
            element={
              <Placeholder
                title="Page not found"
                subtitle=""
                emptyTitle="There's nothing here"
                emptyText="Use the menu to go back to your bills."
              />
            }
          />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
