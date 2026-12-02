import { useCallback, useEffect, useState } from "react";
import { del, get, patch, post } from "../../api";
import { ago } from "../../format";
import type { Radio, Talkgroup } from "../../types";
import { Confirm, Pager, Panel, Tabs, useAction } from "../../components/ui";

type Cat = { id: number; name: string; sort_order: number; talkgroups: number };

export default function Directory() {
  const [tab, setTab] = useState<"tg" | "radio" | "systems" | "categories">("tg");
  const [cats, setCats] = useState<Cat[]>([]);
  const loadCats = useCallback(() => get("/api/admin/categories").then((r) => setCats(r.items)), []);
  useEffect(() => { loadCats(); }, [loadCats]);
  return (
    <div>
      <h1>Systems &amp; Talkgroups</h1>
      <Tabs value={tab} onChange={setTab} tabs={[["tg", "Talkgroups"], ["radio", "Radio IDs / Aliases"], ["systems", "Radio Systems"], ["categories", "Categories"]]} />
      {tab === "tg" && <Talkgroups cats={cats} />}
      {tab === "radio" && <Radios />}
      {tab === "systems" && <Systems />}
      {tab === "categories" && <Categories cats={cats} reload={loadCats} />}
    </div>
  );
}

function Talkgroups({ cats }: { cats: Cat[] }) {
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ total: number; items: Talkgroup[] }>({ total: 0, items: [] });
  const [names, setNames] = useState<Record<number, string>>({});
  const { run } = useAction();
  const load = useCallback(() => {
    const params: any = { q, limit: 100, offset };
    if (filter === "placeholder") params.placeholder = true;
    if (filter === "uncategorized") params.uncategorized = true;
    if (filter.startsWith("c")) params.category_id = filter.slice(1);
    return get("/api/admin/talkgroups", params).then(setData);
  }, [q, filter, offset]);
  useEffect(() => { load(); }, [load]);
  async function update(t: Talkgroup, body: any) {
    const r = await run(() => patch(`/api/admin/talkgroups/${t.id}`, body));
    if (r) setData((d) => ({ ...d, items: d.items.map((x) => (x.id === t.id ? r : x)) }));
  }
  return (
    <Panel flush>
      <div className="filters">
        <input type="search" placeholder="Search name or ID" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
        <select value={filter} onChange={(e) => { setFilter(e.target.value); setOffset(0); }}>
          <option value="">All talkgroups</option>
          <option value="placeholder">Unnamed (placeholder)</option>
          <option value="uncategorized">Uncategorized</option>
          {cats.map((c) => <option key={c.id} value={"c" + c.id}>{c.name}</option>)}
        </select>
        <span className="small muted">New talkgroups are added automatically when first heard. Names you assign never change historical records.</span>
      </div>
      <table className="data">
        <thead><tr><th>TG ID</th><th>System</th><th>Display name</th><th>SDRTrunk label</th><th>Category</th><th title="Notify permitted users on activity">Notify</th><th title="Run two-tone detection">Two-tone</th><th>Last heard</th></tr></thead>
        <tbody>{data.items.map((t) => (
          <tr key={t.id}>
            <td className="mono">{t.tgid}</td>
            <td>{t.system}</td>
            <td>
              <input value={names[t.id] ?? t.custom_name ?? ""} placeholder={`${t.tgid} (placeholder)`} style={{ width: 200 }}
                onChange={(e) => setNames({ ...names, [t.id]: e.target.value })}
                onBlur={() => { if (names[t.id] !== undefined && names[t.id] !== (t.custom_name ?? "")) update(t, { name: names[t.id] || null }); }}
                onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
            </td>
            <td className="small muted">{[t.source_label, t.source_group].filter(Boolean).join(" · ")}</td>
            <td><select value={t.category_id ?? ""} onChange={(e) => update(t, { category_id: e.target.value ? Number(e.target.value) : null })}>
              <option value="">Uncategorized</option>{cats.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></td>
            <td><input type="checkbox" checked={t.notify_activity} onChange={(e) => update(t, { notify_activity: e.target.checked })} /></td>
            <td><input type="checkbox" checked={t.tone_monitor} onChange={(e) => update(t, { tone_monitor: e.target.checked })} /></td>
            <td className="nowrap small">{ago(t.last_seen_at)}</td>
          </tr>
        ))}</tbody>
      </table>
      {data.items.length === 0 && <div className="empty">No talkgroups found.</div>}
      <Pager total={data.total} limit={100} offset={offset} onChange={setOffset} />
    </Panel>
  );
}

function Radios() {
  const [q, setQ] = useState("");
  const [placeholder, setPlaceholder] = useState(false);
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ total: number; items: Radio[] }>({ total: 0, items: [] });
  const [names, setNames] = useState<Record<number, string>>({});
  const { run } = useAction();
  const load = useCallback(() => get("/api/admin/radios", { q, limit: 100, offset, placeholder: placeholder || undefined }).then(setData), [q, offset, placeholder]);
  useEffect(() => { load(); }, [load]);
  async function save(r: Radio) {
    const v = names[r.id];
    if (v === undefined || v === (r.alias ?? "")) return;
    const res = await run(() => patch(`/api/admin/radios/${r.id}`, { alias: v || null }));
    if (res) setData((d) => ({ ...d, items: d.items.map((x) => (x.id === r.id ? res : x)) }));
  }
  return (
    <Panel flush>
      <div className="filters">
        <input type="search" placeholder="Search alias or radio ID" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
        <label className="check"><input type="checkbox" checked={placeholder} onChange={(e) => { setPlaceholder(e.target.checked); setOffset(0); }} />Only radios without an alias</label>
      </div>
      <table className="data">
        <thead><tr><th>Radio ID</th><th>System</th><th>Alias</th><th>Talker alias (from radio)</th><th>Last heard</th></tr></thead>
        <tbody>{data.items.map((r) => (
          <tr key={r.id}>
            <td className="mono">{r.radio_id}</td><td>{r.system}</td>
            <td><input value={names[r.id] ?? r.alias ?? ""} placeholder={`${r.radio_id} (placeholder)`} style={{ width: 220 }}
              onChange={(e) => setNames({ ...names, [r.id]: e.target.value })} onBlur={() => save(r)} onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} /></td>
            <td className="small muted">{r.source_alias}</td>
            <td className="small nowrap">{ago(r.last_seen_at)}</td>
          </tr>
        ))}</tbody>
      </table>
      {data.items.length === 0 && <div className="empty">No radios found.</div>}
      <Pager total={data.total} limit={100} offset={offset} onChange={setOffset} />
    </Panel>
  );
}

function Systems() {
  const [items, setItems] = useState<any[]>([]);
  const { run } = useAction();
  const load = useCallback(() => get("/api/admin/systems").then((r) => setItems(r.items)), []);
  useEffect(() => { load(); }, [load]);
  return (
    <Panel flush>
      <table className="data">
        <thead><tr><th>SDRTrunk system ID</th><th>SDRTrunk label</th><th>Display name</th><th>Talkgroups</th><th>Radios</th><th>Last heard</th></tr></thead>
        <tbody>{items.map((s) => (
          <tr key={s.id}>
            <td className="mono">{s.source_system_id}</td><td>{s.source_label}</td>
            <td><input defaultValue={s.name ?? ""} placeholder={s.source_label || s.source_system_id} onBlur={async (e) => { if (e.target.value !== (s.name ?? "")) { await run(() => patch(`/api/admin/systems/${s.id}`, { name: e.target.value }), "Saved"); load(); } }} /></td>
            <td>{s.talkgroups}</td><td>{s.radios}</td><td className="small">{ago(s.last_seen_at)}</td>
          </tr>
        ))}</tbody>
      </table>
      {items.length === 0 && <div className="empty">No systems have reported yet.</div>}
    </Panel>
  );
}

function Categories({ cats, reload }: { cats: Cat[]; reload: () => void }) {
  const [name, setName] = useState("");
  const [confirm, setConfirm] = useState<Cat | null>(null);
  const { run } = useAction();
  return (
    <Panel flush>
      <table className="data">
        <thead><tr><th>Name</th><th>Order</th><th>Talkgroups</th><th></th></tr></thead>
        <tbody>{cats.map((c) => (
          <tr key={c.id}>
            <td><input defaultValue={c.name} onBlur={async (e) => { if (e.target.value.trim() && e.target.value !== c.name) { await run(() => patch(`/api/admin/categories/${c.id}`, { name: e.target.value, sort_order: c.sort_order }), "Saved"); reload(); } }} /></td>
            <td><input type="number" defaultValue={c.sort_order} style={{ width: 70 }} onBlur={async (e) => { const v = Number(e.target.value); if (v !== c.sort_order) { await run(() => patch(`/api/admin/categories/${c.id}`, { name: c.name, sort_order: v })); reload(); } }} /></td>
            <td>{c.talkgroups}</td>
            <td><button className="btn small danger" onClick={() => setConfirm(c)}>Delete</button></td>
          </tr>
        ))}</tbody>
      </table>
      <div className="filters">
        <input placeholder="New category name" value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn" disabled={!name.trim()} onClick={async () => { await run(() => post("/api/admin/categories", { name, sort_order: cats.length }), "Category added"); setName(""); reload(); }}>Add category</button>
      </div>
      {confirm && <Confirm danger title="Delete category" confirmText="Delete" message={`Delete "${confirm.name}"? Its ${confirm.talkgroups} talkgroup(s) become uncategorized.`}
        onClose={() => setConfirm(null)} onConfirm={async () => { setConfirm(null); await run(() => del(`/api/admin/categories/${confirm.id}`), "Category deleted"); reload(); }} />}
    </Panel>
  );
}
