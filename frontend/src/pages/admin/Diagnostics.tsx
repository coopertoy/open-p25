import { useEffect, useState } from "react";
import { post } from "../../api";
import { fmtTime } from "../../format";
import { live } from "../../live";
import { Panel, Status, useAction } from "../../components/ui";

export default function Diagnostics() {
  const [r, setR] = useState<any>(null);
  const { run, busy } = useAction();
  const go = async () => { const x = await run(() => post("/api/admin/diagnostics")); if (x) setR(x); };
  useEffect(() => { go(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const sw = "serviceWorker" in navigator ? (navigator.serviceWorker.controller ? "active" : "registered, not yet controlling this page") : "not supported";
  return (
    <div>
      <div className="row" style={{ marginBottom: 10 }}>
        <h1 style={{ margin: 0 }}>Diagnostics</h1><span className="spacer" />
        {r && <span className="small muted">Ran {fmtTime(r.ran_at)}</span>}
        <button className="btn primary" disabled={busy} onClick={go}>{busy ? "Running…" : "Run checks again"}</button>
      </div>
      <Panel flush>
        <table className="data">
          <thead><tr><th style={{ width: 200 }}>Check</th><th style={{ width: 90 }}>Status</th><th>Detail</th><th>Suggested action</th></tr></thead>
          <tbody>
            {r?.checks.map((c: any) => (
              <tr key={c.name}>
                <td><b>{c.name}</b></td>
                <td><Status state={c.status === "ok" ? "ok" : c.status === "warning" ? "warn" : "err"}>{c.status}</Status></td>
                <td>{c.detail}</td><td className="small">{c.suggestion}</td>
              </tr>
            ))}
            <tr>
              <td><b>This browser</b></td>
              <td><Status state={live.state === "open" ? "ok" : "err"}>{live.state === "open" ? "ok" : "error"}</Status></td>
              <td>Live connection: {live.state}. Service worker: {sw}. Notifications: {"Notification" in window ? Notification.permission : "unsupported"}. Secure context: {String(window.isSecureContext)}.</td>
              <td className="small">{live.state !== "open" ? "If the live connection never opens behind Cloudflare Tunnel, confirm WebSockets are enabled for the hostname." : ""}</td>
            </tr>
          </tbody>
        </table>
      </Panel>
    </div>
  );
}
