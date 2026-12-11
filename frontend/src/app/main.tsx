/* Customer mobile app entry (port 8003, v4.7): opens straight into the customer's accounts, with app navigation at the bottom.
   Same screens, APIs and rules as the web portal on port 8001 — only the shell differs. */
import React, { lazy, Suspense } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import "../styles.css";
import DirectionsHost from "../cis/dirhost";
import { ToastProvider } from "../notify";

const Portal = lazy(() => import("../portal/Portal"));
(window as any).__APP__ = "app";
try { navigator.serviceWorker?.register("/customer-sw.js"); } catch { /* not supported */ }

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <ToastProvider>
        <DirectionsHost />
        <Suspense fallback={<div className="app-splash"><img src="/app-icon.svg" alt="" width={72} height={72} /></div>}>
          <Routes>
            <Route path="/portal/*" element={<Portal />} />
            <Route path="*" element={<Navigate to="/portal" replace />} />
          </Routes>
        </Suspense>
      </ToastProvider>
    </BrowserRouter>
  </React.StrictMode>
);
