import { ReactNode, useCallback, useEffect, useState } from "react";
import { get, put } from "../../api";
import { useAction } from "../../components/ui";

export type FieldDef = {
  key: string;
  label: string;
  type?: "text" | "number" | "bool" | "select" | "secret" | "json" | "list" | "float";
  options?: [string, string][];
  help?: ReactNode;
  placeholder?: string;
};

export function useSettings() {
  const [values, setValues] = useState<Record<string, any> | null>(null);
  const load = useCallback(() => get("/api/admin/settings").then((r) => setValues(r.values)), []);
  useEffect(() => { load(); }, [load]);
  return { values, load };
}

export function SettingsForm({ fields, onSaved, extra }: { fields: FieldDef[]; onSaved?: () => void; extra?: (draft: Record<string, any>) => ReactNode }) {
  const { values, load } = useSettings();
  const [draft, setDraft] = useState<Record<string, any>>({});
  const [text, setText] = useState<Record<string, string>>({});
  const { run, busy } = useAction();

  useEffect(() => {
    if (!values) return;
    const d: Record<string, any> = {};
    const t: Record<string, string> = {};
    for (const f of fields) {
      d[f.key] = values[f.key];
      if (f.type === "json") t[f.key] = JSON.stringify(values[f.key] ?? {}, null, 1);
      if (f.type === "list") t[f.key] = (values[f.key] || []).join("\n");
    }
    setDraft(d);
    setText(t);
  }, [values]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!values) return <div className="muted">Loading…</div>;

  async function save() {
    const out: Record<string, any> = {};
    for (const f of fields) {
      let v = draft[f.key];
      if (f.type === "json") {
        try { v = JSON.parse(text[f.key] || "{}"); } catch { await run(async () => { throw new Error(`${f.label}: invalid JSON`); }); return; }
      }
      if (f.type === "list") v = (text[f.key] || "").split(/[\n,]/).map((s) => s.trim()).filter(Boolean);
      if (f.type === "number") v = v === "" || v === null ? 0 : Number(v);
      if (f.type === "float") v = v === "" || v === null ? null : Number(v);
      if (JSON.stringify(v) !== JSON.stringify(values![f.key])) out[f.key] = v;
    }
    if (!Object.keys(out).length) return;
    const r = await run(() => put("/api/admin/settings", { values: out }), "Settings saved");
    if (r) { await load(); onSaved?.(); }
  }

  return (
    <div>
      {fields.map((f) => (
        <div className="form-row" key={f.key}>
          <div className="lbl">{f.label}</div>
          <div>
            {f.type === "bool" ? (
              <label className="check"><input type="checkbox" checked={!!draft[f.key]} onChange={(e) => setDraft({ ...draft, [f.key]: e.target.checked })} />Enabled</label>
            ) : f.type === "select" ? (
              <select value={draft[f.key] ?? ""} onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}>
                {f.options!.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            ) : f.type === "json" || f.type === "list" ? (
              <textarea className="mono" rows={4} value={text[f.key] ?? ""} placeholder={f.placeholder} onChange={(e) => setText({ ...text, [f.key]: e.target.value })} />
            ) : (
              <input
                type={f.type === "number" || f.type === "float" ? "number" : f.type === "secret" ? "password" : "text"}
                step={f.type === "float" ? "0.1" : undefined}
                style={{ width: f.type === "number" || f.type === "float" ? 120 : "min(480px, 100%)" }}
                value={draft[f.key] ?? ""}
                placeholder={f.placeholder}
                autoComplete="off"
                onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
              />
            )}
            {f.help && <div className="help">{f.help}</div>}
          </div>
        </div>
      ))}
      {extra?.(draft)}
      <div className="row" style={{ marginTop: 10 }}>
        <button className="btn primary" disabled={busy} onClick={save}>Save changes</button>
      </div>
    </div>
  );
}
