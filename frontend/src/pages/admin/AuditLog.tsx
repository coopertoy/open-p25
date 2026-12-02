import { useCallback, useEffect, useState } from "react";
import { get } from "../../api";
import { fmtTime, localDayEndIso, localDayStartIso } from "../../format";
import { Pager, Panel } from "../../components/ui";

export default function AuditLog() {
  const [f, setF] = useState({ actor: "", action: "", from: "", to: "" });
  const [applied, setApplied] = useState(f);
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ total: number; items: any[] }>({ total: 0, items: [] });
  const load = useCallback(() => get("/api/admin/audit", {
    actor: applied.actor, action: applied.action, limit: 100, offset,
    start: applied.from ? localDayStartIso(applied.from) : "", end: applied.to ? localDayEndIso(applied.to) : "",
  }).then(setData), [applied, offset]);
  useEffect(() => { load(); }, [load]);
  return (
    <div>
      <h1>Audit Log</h1>
      <p className="small muted">Records cannot be edited. Retention is set under Storage &amp; Backups. Passwords and secrets are never logged.</p>
      <Panel flush>
        <form className="filters" onSubmit={(e) => { e.preventDefault(); setOffset(0); setApplied(f); }}>
          <label className="field">Actor<input value={f.actor} onChange={(e) => setF({ ...f, actor: e.target.value })} placeholder="username or mcp:token#id" /></label>
          <label className="field">Action starts with<input value={f.action} onChange={(e) => setF({ ...f, action: e.target.value })} placeholder="e.g. user. or mcp." /></label>
          <label className="field">From<input type="date" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></label>
          <label className="field">To<input type="date" value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} /></label>
          <button className="btn primary">Filter</button>
        </form>
        <table className="data">
          <thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Target</th><th>Result</th><th>Details</th><th>Address</th></tr></thead>
          <tbody>{data.items.map((a) => (
            <tr key={a.id}>
              <td className="nowrap">{fmtTime(a.ts)}</td><td className="nowrap">{a.actor}{a.actor_type !== "user" && <span className="badge" style={{ marginLeft: 4 }}>{a.actor_type}</span>}</td>
              <td className="mono nowrap">{a.action}</td><td className="nowrap">{a.target_type ? `${a.target_type} ${a.target_id ?? ""}` : ""}</td>
              <td>{a.result === "ok" ? <span className="ok">ok</span> : <span className="err">{a.result}</span>}</td>
              <td className="small mono" style={{ maxWidth: 480, overflowWrap: "anywhere" }}>{a.details ? JSON.stringify(a.details) : ""}</td>
              <td className="small">{a.ip}</td>
            </tr>
          ))}</tbody>
        </table>
        {data.items.length === 0 && <div className="empty">No entries.</div>}
        <Pager total={data.total} limit={100} offset={offset} onChange={setOffset} />
      </Panel>
    </div>
  );
}
