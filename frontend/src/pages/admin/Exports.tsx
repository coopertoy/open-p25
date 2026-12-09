import { useEffect, useState } from "react";
import { get } from "../../api";
import { fmtBytes, fmtTime } from "../../format";
import { Panel } from "../../components/ui";
import { exportKindLabel } from "../Recall";

export default function Exports() {
  const [items, setItems] = useState<any[]>([]);
  useEffect(() => {
    const load = () => get("/api/exports").then((r) => setItems(r.items)).catch(() => {});
    load();
    const t = window.setInterval(load, 5000);
    return () => window.clearInterval(t);
  }, []);
  return (
    <div>
      <h1>Exports</h1>
      <p className="small muted">Exports are created from Recall (Export…) or by MCP clients. Files are removed automatically after the export retention period (Storage &amp; Backups).</p>
      <Panel flush>
        <table className="data">
          <thead><tr><th>Requested</th><th>By</th><th>Format</th><th>Filters</th><th>Status</th><th className="right">Rows</th><th className="right">Size</th><th></th></tr></thead>
          <tbody>{items.map((j) => (
            <tr key={j.id}>
              <td className="nowrap">{fmtTime(j.created_at)}</td><td>{j.requested_by}</td><td>{exportKindLabel(j.kind)}</td>
              <td className="small mono">{Object.entries(j.filters).map(([k, v]) => `${k}=${Array.isArray(v) ? v.length + " items" : v}`).join("; ")}</td>
              <td>{j.status === "failed" ? <span className="err">{j.error}</span> : j.status}</td>
              <td className="right">{j.row_count ?? "—"}</td><td className="right">{fmtBytes(j.size_bytes)}</td>
              <td>{j.download_url && <a href={j.download_url}>Download</a>}</td>
            </tr>
          ))}</tbody>
        </table>
        {items.length === 0 && <div className="empty">No exports.</div>}
      </Panel>
    </div>
  );
}
