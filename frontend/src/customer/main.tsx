/* Customer website, self-service portal and installable customer app (served on its own port, v4.4). */
import React, { lazy, Suspense } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import "../styles.css";
import DirectionsHost from "../cis/dirhost";
import "./site.css";
import { ToastProvider } from "../notify";
import Site from "./Site";

const Portal = lazy(() => import("../portal/Portal"));
(window as any).__APP__ = "customer";
try { navigator.serviceWorker?.register("/customer-sw.js"); } catch { /* not supported */ }

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <ToastProvider>
        <DirectionsHost />
        <Suspense fallback={<div className="site-loading">Loading…</div>}>
          <Routes>
            <Route path="/portal/*" element={<Portal />} />
            <Route path="/*" element={<Site />} />
          </Routes>
        </Suspense>
      </ToastProvider>
    </BrowserRouter>
  </React.StrictMode>
);
