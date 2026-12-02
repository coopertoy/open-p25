import { useCallback, useEffect, useState } from "react";
import { get, post } from "../../api";
import { fmtBytes, fmtTime } from "../../format";
import { Confirm, Panel, Status, useAction } from "../../components/ui";
import { SettingsForm } from "./SettingsForm";

export default function StorageBackups() {
  const [st, setSt] = useState<any>(null);
  const [bk, setBk] = useState<any>(null);
  const [confirmRetention, setConfirmRetention] = useState(false);
  const { run, busy } = useAction();
  const load = useCallback(() => { get("/api/admin/storage").then(setSt); get("/api/admin/backups").then(setBk); }, []);
  useEffect(() => { load(); }, [load]);
  const usedPct = st && st.total_bytes ? Math.round(((st.total_bytes - st.free_bytes) / st.total_bytes) * 100) : 0;
  return (
    <div>
      <h1>Storage &amp; Backups</h1>
      <div className="grid2">
        <div>
          <Panel title="Recording storage">
            {st && <>
              {st.warning && <div className="alert err">{st.warning}</div>}
              <dl className="kv">
                <dt>Location</dt><dd className="mono">{st.recordings_dir}</dd>
                <dt>Status</dt><dd><Status state={st.available && st.writable ? "ok" : "err"}>{st.available ? (st.writable ? "Available and writable" : "NOT writable") : "Unavailable"}</Status></dd>
                <dt>Disk</dt><dd>{fmtBytes(st.free_bytes)} free of {fmtBytes(st.total_bytes)} ({usedPct}% used)</dd>
                <dt>Original audio</dt><dd>{fmtBytes(st.recordings_bytes)} in {st.recording_count.toLocaleString()} recordings ({st.protected_count} protected)</dd>
                <dt>Oldest recording</dt><dd>{st.oldest ? fmtTime(st.oldest) : "—"}</dd>
                <dt>Database</dt><dd>{fmtBytes(st.database_bytes)} (metadata, transcripts, settings)</dd>
              </dl>
              <div className="level" style={{ width: `${usedPct}%`, marginTop: 8, background: usedPct > 90 ? "var(--err)" : "var(--accent)" }} />
            </>}
          </Panel>
          <Panel title="Storage and retention settings">
            <SettingsForm onSaved={load} fields={[
              { key: "storage.recordings_dir", label: "Recordings directory", placeholder: "/recordings", help: "Path inside the container, e.g. /recordings, which the Unraid template maps to a share (Docker tab → Edit → Recordings). Blank = /data/recordings (the appdata location). Changing it affects new recordings only: existing files are not moved and keep playing from where they are, so keep the old location mapped." },
              { key: "storage.min_free_mb", label: "Minimum free space (MB)", type: "number", help: "Below this, new calls are refused and SDRTrunk's connection test fails so SDRTrunk holds calls in its own queue (up to its maximum recording age). The dashboard warns as well." },
              { key: "storage.warn_free_percent", label: "Warn when free space below (%)", type: "number" },
              { key: "retention.recordings_days", label: "Keep recordings for (days)", type: "number", help: "0 = keep forever. Protected recordings are never deleted automatically." },
              { key: "retention.run_hour", label: "Run retention at hour (UTC, 0–23)", type: "number" },
              { key: "retention.audit_days", label: "Keep audit log for (days)", type: "number", help: "0 = keep forever." },
              { key: "retention.exports_days", label: "Keep export files for (days)", type: "number" },
            ]} />
            <div className="row" style={{ marginTop: 10 }}>
              <button className="btn" disabled={busy} onClick={() => setConfirmRetention(true)}>Run retention now…</button>
            </div>
          </Panel>
        </div>
        <div>
          <Panel title="Backups">
            <div className="alert info small">Backups contain the <b>database and all configuration</b> (accounts, permissions, aliases, talkgroups, profiles, tone pairs, traffic groups, transcripts, audit log). <b>Original audio files are not included</b> — back up the recordings share separately (for example with an Unraid backup plugin). See docs/BACKUP_RESTORE.md for the restore procedure.</div>
            {bk?.destination_problem && <div className="alert warn">{bk.destination_problem}</div>}
            <SettingsForm onSaved={load} fields={[
              { key: "backup.enabled", label: "Scheduled backups", type: "bool" },
              { key: "backup.destination", label: "Destination directory", placeholder: "/backups", help: "A directory mapped from the Unraid host (not the appdata folder)." },
              { key: "backup.interval_hours", label: "Every (hours)", type: "number" },
              { key: "backup.run_hour", label: "Daily run hour (UTC, 0–23)", type: "number", help: "Used when the interval is 24 hours or more." },
              { key: "backup.keep", label: "Backups to keep", type: "number" },
            ]} />
            <div className="row" style={{ marginTop: 10 }}>
              <button className="btn primary" disabled={busy} onClick={async () => { const r = await run(() => post("/api/admin/backups/run")); if (r) { load(); } }}>{busy ? "Backing up…" : "Back up now"}</button>
            </div>
          </Panel>
          <Panel title="Backup history" flush>
            <table className="data">
              <thead><tr><th>Started</th><th>Trigger</th><th>Status</th><th>File</th><th className="right">Size</th></tr></thead>
              <tbody>{bk?.items.map((b: any) => (
                <tr key={b.id}><td className="nowrap">{fmtTime(b.started_at)}</td><td>{b.trigger}</td>
                  <td>{b.status === "ok" ? <span className="ok">ok</span> : <span className="err" title={b.error}>{b.status}: {b.error}</span>}</td>
                  <td className="mono small">{b.file}</td><td className="right">{fmtBytes(b.size_bytes)}</td></tr>
              ))}</tbody>
            </table>
            {!bk?.items.length && <div className="empty">No backups have run.</div>}
          </Panel>
        </div>
      </div>
      {confirmRetention && <Confirm danger title="Run retention now" confirmText="Run retention"
        message="Unprotected recordings older than the retention period, and their audio files, will be permanently deleted now. Protected recordings are kept. This is recorded in the audit log."
        onClose={() => setConfirmRetention(false)} onConfirm={async () => { setConfirmRetention(false); const r = await run(() => post("/api/admin/retention/run")); if (r) { alert(`Retention complete: ${r.recordings} recordings, ${r.audit} audit entries and ${r.exports} exports removed.`); load(); } }} />}
    </div>
  );
}
