import { ReactNode, useEffect, useRef, useState, createContext, useContext, useCallback } from "react";

export function Panel({ title, actions, children, flush }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; flush?: boolean }) {
  return (
    <div className="panel">
      {title !== undefined && (
        <div className="panel-head">
          <span>{title}</span>
          <span className="spacer" />
          {actions}
        </div>
      )}
      <div className={"panel-body" + (flush ? " flush" : "")}>{children}</div>
    </div>
  );
}

export function Modal({ title, onClose, children, footer, wide }: { title: ReactNode; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={"modal" + (wide ? " wide" : "")} role="dialog" aria-modal="true">
        <div className="modal-head"><span>{title}</span><span className="spacer" /><button className="btn small" onClick={onClose} aria-label="Close">Close</button></div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function Status({ state, children }: { state: "ok" | "warn" | "err" | "idle"; children: ReactNode }) {
  return <span className="nowrap"><span className={"dot " + (state === "idle" ? "" : state)} />{children}</span>;
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: [T, string][]; value: T; onChange: (v: T) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map(([k, label]) => (
        <button key={k} role="tab" aria-selected={value === k} className={value === k ? "active" : ""} onClick={() => onChange(k)}>{label}</button>
      ))}
    </div>
  );
}

export function Pager({ total, limit, offset, onChange }: { total: number | null; limit: number; offset: number; onChange: (o: number) => void }) {
  const t = total ?? 0;
  return (
    <div className="pager small">
      <span className="muted">{t === 0 ? "No results" : `${offset + 1}–${Math.min(offset + limit, t)} of ${t.toLocaleString()}`}</span>
      <span className="spacer" />
      <button className="btn small" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>Previous</button>
      <button className="btn small" disabled={offset + limit >= t} onClick={() => onChange(offset + limit)}>Next</button>
    </div>
  );
}

/* ---------- toasts ---------- */
type Toast = { id: number; text: string; kind: "info" | "ok" | "err" };
const ToastCtx = createContext<(text: string, kind?: Toast["kind"]) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const n = useRef(0);
  const push = useCallback((text: string, kind: Toast["kind"] = "info") => {
    const id = ++n.current;
    setItems((x) => [...x.slice(-4), { id, text, kind }]);
    window.setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), kind === "err" ? 8000 : 4000);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" aria-live="polite">
        {items.map((t) => <div key={t.id} className={"toast " + t.kind}>{t.text}</div>)}
      </div>
    </ToastCtx.Provider>
  );
}

/** Run an async action, reporting errors as toasts. */
export function useAction() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = useCallback(async <T,>(fn: () => Promise<T>, success?: string): Promise<T | undefined> => {
    setBusy(true);
    try {
      const r = await fn();
      if (success) toast(success, "ok");
      return r;
    } catch (e: any) {
      toast(e?.message || "Something went wrong", "err");
      return undefined;
    } finally {
      setBusy(false);
    }
  }, [toast]);
  return { run, busy };
}

export function MultiSelect<T extends { id: number }>({
  items, selected, onChange, label, render, group, placeholder = "All",
}: {
  items: T[]; selected: number[]; onChange: (ids: number[]) => void; label: (t: T) => string;
  render?: (t: T) => ReactNode; group?: (t: T) => string; placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);
  const sel = new Set(selected);
  const filtered = items.filter((t) => !q || label(t).toLowerCase().includes(q.toLowerCase()));
  let lastGroup: string | null = null;
  return (
    <div className="multiselect" ref={ref}>
      <button type="button" className="btn ms-button" onClick={() => setOpen(!open)}>
        <span>{selected.length === 0 ? placeholder : selected.length === 1 ? label(items.find((i) => i.id === selected[0]) || ({ id: 0 } as T)) : `${selected.length} selected`}</span>
        <span className="muted">▾</span>
      </button>
      {open && (
        <div className="ms-pop">
          <div style={{ padding: 6, borderBottom: "1px solid var(--border)" }} className="row">
            <input type="search" placeholder="Filter…" value={q} onChange={(e) => setQ(e.target.value)} className="grow" autoFocus />
            <button type="button" className="btn small" onClick={() => onChange([])}>Clear</button>
          </div>
          <div className="ms-list">
            {filtered.map((t) => {
              const g = group ? group(t) : null;
              const head = g !== null && g !== lastGroup;
              lastGroup = g;
              return (
                <div key={t.id}>
                  {head && <div className="small muted" style={{ padding: "4px 8px 0", textTransform: "uppercase" }}>{g}</div>}
                  <label className="ms-item">
                    <input type="checkbox" checked={sel.has(t.id)} onChange={() => onChange(sel.has(t.id) ? selected.filter((x) => x !== t.id) : [...selected, t.id])} />
                    {render ? render(t) : label(t)}
                  </label>
                </div>
              );
            })}
            {filtered.length === 0 && <div className="empty">No matches</div>}
          </div>
        </div>
      )}
    </div>
  );
}

export function Confirm({ title, message, confirmText = "Confirm", danger, onConfirm, onClose, requireText }: {
  title: string; message: ReactNode; confirmText?: string; danger?: boolean; onConfirm: () => void; onClose: () => void; requireText?: string;
}) {
  const [typed, setTyped] = useState("");
  return (
    <Modal title={title} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className={"btn " + (danger ? "danger" : "primary")} disabled={!!requireText && typed !== requireText} onClick={onConfirm}>{confirmText}</button>
    </>}>
      <div>{message}</div>
      {requireText && <label className="field" style={{ marginTop: 10 }}>Type {requireText} to confirm<input value={typed} onChange={(e) => setTyped(e.target.value)} /></label>}
    </Modal>
  );
}
