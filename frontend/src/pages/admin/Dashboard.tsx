import { Fragment, useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { get } from "../../api";
import { ago, fmtBytes, fmtDur, fmtTime, radioLabel } from "../../format";
import { live } from "../../live";
import type { Transmission } from "../../types";
import { Panel, Status } from "../../components/ui";

export function sdrState(s: string): "ok" | "warn" | "err" | "idle" {
  return s === "receiving" ? "ok" : s === "idle" || s === "waiting" || s === "tested" ? "warn" : s === "disabled" ? "idle" : "err";
}
export function whisperState(s: string): "ok" | "warn" | "err" | "idle" {
  return s === "ok" || s === "idle" ? "ok" : s === "error" ? "err" : s === "unconfigured" ? "warn" : "idle";
}

export default function Dashboard() {
  const [d, setD] = useState<any>(null);
  const [activity, setActivity] = useState<Transmission[]>([]);
  const load = useCallback(() => get("/api/admin/dashboard").then((x) => { setD(x); setActivity((a) => (a.length ? a : x.recent_transmissions)); }).catch(() => {}), []);
  useEffect(() => {
    load();
    const t = window.setInterval(load, 15000);
    live.setAdminFeed(true);
    const off = live.on((m) => {
      if (m.type === "transmission") setActivity((a) => [m.data, ...a.filter((x) => x.id !== m.data.id)].slice(0, 15));
      if (m.type === "paging") load();
    });
    return () => { window.clearInterval(t); live.setAdminFeed(false); off(); };
  }, [load]);
  if (!d) return <div className="muted">Loading…</div>;
  const c = d.counts;
  const st = d.storage;
  const usedPct = st.total_bytes ? Math.round(((st.total_bytes - st.free_bytes) / st.total_bytes) * 100) : 0;
  return (
    <div>
      <h1>Dashboard</h1>
      {st.warning && <div className="alert err">{st.warning}</div>}
      {d.sdrtrunk.storage_warning && d.sdrtrunk.storage_warning !== st.warning && <div className="alert err">{d.sdrtrunk.storage_warning}</div>}
      <div className="stat-row">
        <div className="stat"><div className="label">Transmissions (24h)</div><div className="value">{c.transmissions_24h.toLocaleString()}</div></div>
        <div className="stat"><div className="label">Recordings stored</div><div className="value">{st.recording_count.toLocaleString()}</div></div>
        <div className="stat"><div className="label">Pages (24h)</div><div className="value">{c.paging_24h}</div></div>
        <div className="stat"><div className="label">Unknown tones to review</div><div className="value">{c.unknown_tones_unreviewed}</div></div>
        <div className="stat"><div className="label">Online now</div><div className="value">{d.active_users.length}</div></div>
        <div className="stat"><div className="label">Whisper queue</div><div className="value">{d.whisper.queue.queued + d.whisper.queue.running}</div></div>
      </div>
      <div className="grid2">
        <Panel title="System health" actions={<Link to="/admin/diagnostics" className="small">Run diagnostics</Link>}>
          <dl className="kv">
            <dt>SDRTrunk ingest</dt><dd><Status state={sdrState(d.sdrtrunk.state)}>{d.sdrtrunk.message}</Status> <span className="muted small">last call {ago(d.sdrtrunk.last_call_at)}</span></dd>
            <dt>Whisper</dt><dd><Status state={whisperState(d.whisper.state)}>{d.whisper.state}</Status> <span className="muted small">{d.whisper.queue.queued} queued · {d.whisper.queue.failed} failed · last success {ago(d.whisper.last_success_at)}</span></dd>
            <dt>Storage</dt><dd><Status state={st.warning ? "err" : "ok"}>{fmtBytes(st.free_bytes)} free of {fmtBytes(st.total_bytes)} ({usedPct}% used)</Status></dd>
            <dt>Recordings</dt><dd>{fmtBytes(st.recordings_bytes)} · {st.protected_count} protected · retention {st.retention_days ? `${st.retention_days} days` : "keep forever"}</dd>
            <dt>Database</dt><dd>{fmtBytes(st.database_bytes)}</dd>
            <dt>Last backup</dt><dd>{d.last_backup ? <Status state={d.last_backup.status === "ok" ? "ok" : "err"}>{fmtTime(d.last_backup.started_at)} — {d.last_backup.status}{d.last_backup.error ? `: ${d.last_backup.error}` : ""}</Status> : <span className="warn">No backups yet</span>}</dd>
            <dt>Directory</dt><dd>{c.talkgroups} talkgroups ({c.unnamed_talkgroups} unnamed) · {c.radios} radios ({c.unnamed_radios} without alias)</dd>
            <dt>Accounts</dt><dd>{c.users} users · {c.devices} devices · {c.sessions} active sessions</dd>
            <dt>Online</dt><dd>{d.active_users.join(", ") || "—"} <span className="muted small">({d.live_connections} live connections)</span></dd>
          </dl>
        </Panel>
        <Panel title="Recent two-tone pages" actions={<Link to="/admin/paging" className="small">All paging events</Link>} flush>
          <table className="data">
            <thead><tr><th>Time</th><th>Talkgroup</th><th>Tone pair</th><th>Tones (Hz)</th></tr></thead>
            <tbody>
              {d.recent_paging.map((p: any) => (
                <tr key={p.id}><td className="nowrap">{fmtTime(p.detected_at)}</td><td>{p.talkgroup}</td><td>{p.definition || <span className="muted">Unknown</span>}</td><td className="mono">{p.tone_a_hz} / {p.tone_b_hz}</td></tr>
              ))}
            </tbody>
          </table>
          {d.recent_paging.length === 0 && <div className="empty">No paging events detected.</div>}
        </Panel>
      </div>
      <Panel title="Live radio activity (all talkgroups)" flush>
        <table className="data">
          <thead><tr><th>Time</th><th>System</th><th>Talkgroup</th><th>Radio</th><th className="right">Dur.</th><th>Transcript</th></tr></thead>
          <tbody>
            {activity.map((t) => (
              <tr key={t.id}><td className="nowrap mono">{fmtTime(t.started_at)}</td><td>{t.system}</td><td>{t.talkgroup}</td><td className="nowrap">{radioLabel(t)}</td><td className="right">{fmtDur(t.duration_ms)}</td><td className="transcript">{t.transcript || <span className="muted">—</span>}</td></tr>
            ))}
          </tbody>
        </table>
        {activity.length === 0 && <div className="empty">No transmissions received yet. See Integrations → SDRTrunk for setup.</div>}
      </Panel>
      <Panel title="Background tasks">
        <dl className="kv">
          {Object.entries(d.tasks).map(([k, v]: any) => (
            <Fragment key={k}><dt>{k}</dt><dd>{v.last_run_at ? <Status state={v.ok ? "ok" : "err"}>{fmtTime(v.last_run_at)} — {v.message}</Status> : <span className="muted">Not run since start-up</span>}</dd></Fragment>
          ))}
        </dl>
      </Panel>
    </div>
  );
}
