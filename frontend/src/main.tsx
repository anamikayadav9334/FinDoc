import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import "./theme.css";
import "./app.css";
import { fetchStatus, type AppStatus } from "./api";
import { AppShell } from "./components/AppShell";
import { Placeholder } from "./pages/Placeholder";
import { BillsPage } from "./pages/Bills";
import { DashboardPage } from "./pages/Dashboard";
import { LandingPage } from "./pages/Landing";
import { ReviewPage } from "./pages/Review";
import { UploadPage } from "./pages/Upload";

/** True when opened from the internet rather than this computer or the home network. */
function isPublicHost() {
  const h = window.location.hostname;
  return !(h === "localhost" || h === "127.0.0.1" || h === "[::1]" || /^(10|192\.168|172\.(1[6-9]|2\d|3[01]))\./.test(h) || h.endsWith(".local"));
}

function App() {
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchStatus()
      .then(setStatus)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  const previewLanding = new URLSearchParams(window.location.search).has("landing");
  if (previewLanding || (error && isPublicHost())) return <LandingPage />;

  return (
    <BrowserRouter>
      <Routes>
        <Route element={<AppShell status={status} error={error} />}>
          <Route index element={<DashboardPage />} />
          <Route path="upload" element={<UploadPage />} />
          <Route path="bills" element={<BillsPage />} />
          <Route path="bills/:id" element={<ReviewPage />} />
          <Route
            path="reports"
            element={
              <Placeholder
                title="Reports"
                subtitle="Monthly summary, fees breakdown, GST summary and top vendors."
                emptyTitle="No confirmed bills"
                emptyText="Reports are built only from bills you've confirmed."
                taxNote
              />
            }
          />
          <Route
            path="ask"
            element={
              <Placeholder
                title="Ask FinDoc"
                subtitle="Ask a question about your confirmed bills."
                emptyTitle="Nothing to ask about yet"
                emptyText="Confirm a few bills first, then ask things like “How much did I spend on delivery fees last month?”"
              />
            }
          />
          <Route
            path="settings"
            element={
              <Placeholder
                title="Settings"
                subtitle="Mode, AI providers, spend cap, retention and your data."
                emptyTitle="Settings coming soon"
                emptyText="For now, change settings in the .env file and restart."
              />
            }
          />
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
