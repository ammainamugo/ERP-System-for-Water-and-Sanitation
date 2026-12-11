import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Icon } from "./icons";

export type ToastTone = "success" | "error" | "warning" | "info";
type Toast = { id: number; tone: ToastTone; title: string; text?: string; link?: [string, string] };
type Notify = (t: Omit<Toast, "id">) => void;

const Ctx = createContext<Notify>(() => {});
export const useNotify = () => useContext(Ctx);

const LIFE: Record<ToastTone, number> = { success: 7000, info: 6000, warning: 14000, error: 20000 };
const ICON: Record<ToastTone, string> = { success: "check", error: "alert", warning: "alert", info: "info" };

/** System alerts shown at the top right; they stay on screen whatever page is open. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const seq = useRef(0);
  const close = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const notify = useCallback<Notify>((t) => {
    const id = ++seq.current;
    setToasts((all) => [...all.slice(-4), { ...t, id }]);
    setTimeout(() => close(id), LIFE[t.tone]);
  }, [close]);
  useEffect(() => {
    const h = (e: Event) => notify({ tone: "info", title: "Approval recorded — more levels needed", text: (e as CustomEvent).detail });
    window.addEventListener("approval:pending", h);
    return () => window.removeEventListener("approval:pending", h);
  }, [notify]);

  return (
    <Ctx.Provider value={notify}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.tone}`}>
            <span className="toast-icon"><Icon name={ICON[t.tone]} size={18} /></span>
            <div className="toast-body">
              <b>{t.title}</b>
              {t.text && <div>{t.text}</div>}
              {t.link && <Link to={t.link[0]} onClick={() => close(t.id)}>{t.link[1]}</Link>}
            </div>
            <button className="toast-x" aria-label="Dismiss" onClick={() => close(t.id)}><Icon name="x" size={14} /></button>
          </div>
        ))}
      </div>
    </Ctx.Provider>
  );
}
