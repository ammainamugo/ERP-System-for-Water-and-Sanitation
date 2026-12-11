/* Employee mobile app entry (served on its own port, v4.4). The same sign-in, rights and offline queue as the
   phone app in the back office; what each person sees follows the rights the administrator gave their profile. */
import React from "react";
import { AskHost } from "../components/AskHost";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import "../styles.css";
import DirectionsHost from "../cis/dirhost";
import { AuthProvider } from "../auth";
import Field from "../cis/Field";
import { ToastProvider } from "../notify";
import { deviceId } from "../cis/FieldMore";

deviceId();   // every call from this app carries the phone's id (X-Device-Id), so a blocked phone is stopped at the door

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <ToastProvider>
        <AuthProvider>
          <DirectionsHost />
        <AskHost />
          <Field />
        </AuthProvider>
      </ToastProvider>
    </BrowserRouter>
  </React.StrictMode>
);
