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

function App() {
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchStatus()
      .then(setStatus)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  return (
    <BrowserRouter>
      <Routes>
        <Route element={<AppShell status={status} error={error} />}>
          <Route
            index
            element={
              <Placeholder
                title="Dashboard"
                subtitle="This month's totals, bills to review and recent checks."
                emptyTitle="No bills yet"
                emptyText="Upload a bill or try a sample to see totals and checks here."
                taxNote
              />
            }
          />
          <Route
            path="upload"
            element={
              <Placeholder
                title="Upload bills"
                subtitle="Drop PDFs, photos or screenshots, up to 50 at once."
                emptyTitle="Nothing uploaded"
                emptyText="Uploading arrives in the next milestones."
              />
            }
          />
          <Route
            path="bills"
            element={
              <Placeholder
                title="Bills & review"
                subtitle="Search, filter, review and confirm your bills."
                emptyTitle="No bills to review"
                emptyText="Bills appear here once they've been read and checked."
              />
            }
          />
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
