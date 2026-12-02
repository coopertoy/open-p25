import { useCallback, useEffect, useState } from "react";
import { get, post } from "../../api";
import { ago, fmtTime } from "../../format";
import { Panel, Status, Tabs, useAction } from "../../components/ui";
import { SettingsForm } from "./SettingsForm";
import { sdrState, whisperState } from "./Dashboard";

export default function Integrations() {
  const [tab, setTab] = useState<"sdr" | "whisper">("sdr");
  return (
    <div>
      <h1>Integrations</h1>
      <Tabs value={tab} onChange={setTab} tabs={[["sdr", "SDRTrunk"], ["whisper", "Whisper transcription"]]} />
      {tab === "sdr" ? <SdrTrunk /> : <Whisper />}
    </div>
  );
}

function SdrTrunk() {
  const [s, setS] = useState<any>(null);
  const load = useCallback(() => get("/api/admin/integrations/sdrtrunk").then(setS), []);
  useEffect(() => { load(); const t = window.setInterval(load, 10000); return () => window.clearInterval(t); }, [load]);
  if (!s) return <div className="muted">Loading…</div>;
  return (
    <div className="grid2">
      <div>
        <Panel title="Status" actions={<button className="btn small" onClick={load}>Refresh</button>}>
          <dl className="kv">
            <dt>State</dt><dd><Status state={sdrState(s.state)}>{s.message}</Status></dd>
            <dt>Last call</dt><dd>{s.last_call_at ? `${fmtTime(s.last_call_at)} (${ago(s.last_call_at)})` : "—"}</dd>
            <dt>Last connection test</dt><dd>{s.last_test_at ? `${fmtTime(s.last_test_at)} (${s.last_test_result || "ok"})` : "—"}</dd>
            <dt>Since start-up</dt><dd><b>{s.accepted} calls stored</b> · {s.duplicates} duplicates ignored · {s.rejected} rejected · {s.errors} storage errors · {s.tests} connection tests</dd>
            {s.last_rejection && <><dt>Last rejection</dt><dd className="warn">{s.last_rejection} ({ago(s.last_rejection_at)})</dd></>}
            <dt>Last source</dt><dd>{s.last_source || "—"}</dd>
            {s.last_error && <><dt>Last error</dt><dd className="err">{s.last_error} ({ago(s.last_error_at)})</dd></>}
          </dl>
        </Panel>
        <Panel title="Settings">
          <SettingsForm onSaved={load} fields={[
            { key: "sdrtrunk.enabled", label: "Accept calls from SDRTrunk", type: "bool" },
            { key: "sdrtrunk.api_key", label: "API key", type: "secret", help: "Optional. If set, it must match the API Key in SDRTrunk's stream settings. Leave blank to accept any key (recommended only on a trusted LAN)." },
            { key: "sdrtrunk.allowed_ips", label: "Allowed source addresses", type: "list", placeholder: "192.168.1.20\n10.0.0.0/24", help: "Optional. One IP or CIDR per line. Leave empty to allow any address." },
            { key: "sdrtrunk.stale_after_minutes", label: "Warn after no calls for (minutes)", type: "number" },
          ]} />
        </Panel>
      </div>
      <div>
        <Panel title="How to connect SDRTrunk">
          <p>SDRTrunk sends each completed call to Open-P25 using its built-in <b>Rdio Scanner</b> streaming output. Open-P25 stores the audio file exactly as received.</p>
          <ol style={{ paddingLeft: 18, margin: "6px 0" }}>
            <li>In SDRTrunk open <b>View → Playlist Editor → Streaming</b> and add a stream of type <b>Rdio Scanner</b>.</li>
            <li>Set <b>Host</b> to <code className="secret-box" style={{ display: "inline-block", padding: "1px 4px" }}>{s.upload_url}</code> (use the LAN address of this server if SDRTrunk runs on your network).</li>
            <li>Set <b>API Key</b> to the key configured here (any value if none is configured) and <b>System ID</b> to a number identifying this radio system.</li>
            <li>Press SDRTrunk's test/connect: the state here changes to "connection test received". A passing test only proves the address and key; confirm that <b>calls stored</b> goes up once traffic is heard.</li>
            <li>In the <b>Aliases</b> tab, add the stream to the aliases (talkgroups) that should be recorded — SDRTrunk only streams aliased calls with a stream assigned.</li>
          </ol>
          <p className="small muted"><b>What happens when uploads fail</b> (from SDRTrunk's Rdio Scanner broadcaster source): an upload that gets an error answer is logged in SDRTrunk as failed and is <b>not resent</b>. While SDRTrunk's connection test fails (Open-P25 offline, ingest disabled, or recording storage full or unwritable), SDRTrunk keeps new calls in memory and sends them once the test passes, but only up to its maximum recording age, and the queue is lost if SDRTrunk restarts. Open-P25 recognises duplicates and does not store them twice.</p>
        </Panel>
        <Panel title="Recent ingest problems" flush>
          <table className="data">
            <thead><tr><th>Time</th><th>Level</th><th>Message</th></tr></thead>
            <tbody>{s.events.map((e: any, i: number) => <tr key={i}><td className="nowrap">{fmtTime(e.ts)}</td><td className={e.level === "error" ? "err" : "warn"}>{e.level}</td><td>{e.message}<div className="small muted">{e.source}</div>{e.details && <div className="small muted mono wrap-anywhere">{Object.entries(e.details).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(",") : v}`).join(" · ")}</div>}</td></tr>)}</tbody>
          </table>
          {s.events.length === 0 && <div className="empty">No problems recorded.</div>}
        </Panel>
      </div>
    </div>
  );
}

const OPTION_NAMES: Record<string, string> = { model: "Model", language: "Language", task: "Task", prompt: "Initial prompt", temperature: "Temperature", extra_options: "Additional options", api_key: "API key" };

function OptionSupport({ type, supported }: { type?: string; supported?: Record<string, string[]> }) {
  if (!type || !supported?.[type]) return null;
  const ok = supported[type];
  const ignored = Object.keys(OPTION_NAMES).filter((k) => !ok.includes(k));
  if (!ignored.length) return null;
  return <div className="alert info small" style={{ marginTop: 10 }}>With this service type these settings are <b>not sent</b> and have no effect: {ignored.map((k) => OPTION_NAMES[k]).join(", ")}.</div>;
}

function Whisper() {
  const [s, setS] = useState<any>(null);
  const [test, setTest] = useState<any>(null);
  const { run, busy } = useAction();
  const load = useCallback(() => get("/api/admin/integrations/whisper").then(setS), []);
  useEffect(() => { load(); const t = window.setInterval(load, 10000); return () => window.clearInterval(t); }, [load]);
  return (
    <div className="grid2">
      <Panel title="Whisper service">
        <p className="small muted">Whisper runs as a separate service: an OpenAI-compatible server (faster-whisper-server/Speaches), whisper-asr-webservice, or a Wyoming service such as wyoming-faster-whisper (the Home Assistant Whisper container, port 10300). Open-P25 sends it a copy of each recording; the original is never changed. If the service is down, recording continues and transcription jobs wait in the queue.</p>
        <SettingsForm onSaved={() => { setTest(null); load(); }} fields={[
          { key: "whisper.enabled", label: "Transcribe new recordings", type: "bool" },
          { key: "whisper.api_type", label: "Service API", type: "select", options: [["openai", "OpenAI-compatible (/v1/audio/transcriptions)"], ["asr_webservice", "whisper-asr-webservice (/asr)"], ["wyoming", "Wyoming protocol (wyoming-faster-whisper)"]] },
          { key: "whisper.base_url", label: "Service address", placeholder: "http://192.168.1.50:8000 or tcp://192.168.1.50:10300", help: "As reachable from the Open-P25 container. HTTP services: http://host:port. Wyoming: tcp://host:port." },
          { key: "whisper.api_key", label: "API key (if required)", type: "secret" },
          { key: "whisper.model", label: "Model", placeholder: "e.g. Systran/faster-whisper-small.en", help: "Use “Test connection” to list the models the service actually offers. Wyoming and whisper-asr-webservice use the model loaded when the service started." },
          { key: "whisper.language", label: "Language", placeholder: "en (blank = auto-detect)" },
          { key: "whisper.task", label: "Task", type: "select", options: [["transcribe", "Transcribe"], ["translate", "Translate to English"]] },
          { key: "whisper.prompt", label: "Initial prompt", help: "Optional vocabulary hint, e.g. unit names and street names." },
          { key: "whisper.temperature", label: "Temperature", type: "float", help: "Blank = service default." },
          { key: "whisper.extra_options", label: "Additional service options (JSON)", type: "json", help: "Passed through unchanged, e.g. {\"vad_filter\": true}. Options the service does not support are reported in the error log." },
          { key: "whisper.concurrency", label: "Concurrent requests", type: "number" },
          { key: "whisper.timeout_seconds", label: "Request timeout (s)", type: "number" },
          { key: "whisper.min_duration_ms", label: "Skip recordings shorter than (ms)", type: "number" },
          { key: "whisper.retry_base_seconds", label: "First retry after (s)", type: "number" },
          { key: "whisper.retry_max_seconds", label: "Maximum retry interval (s)", type: "number" },
          { key: "whisper.max_attempts", label: "Give up after attempts", type: "number", help: "Counts only failures specific to one recording (the service rejected it, or it cannot be decoded). 0 = never give up. Outages never use up attempts: the queue pauses and the service is re-tried with increasing intervals." },
        ]} extra={(draft) => (<>
          <OptionSupport type={draft["whisper.api_type"]} supported={s?.supported_options} />
          <div className="row" style={{ marginTop: 10 }}>
            <button className="btn" disabled={busy} onClick={async () => { const r = await run(() => post("/api/admin/integrations/whisper/test", { values: draft })); if (r) setTest(r); }}>Test connection</button>
            {test && <Status state={test.ok ? "ok" : "err"}>{test.message}</Status>}
          </div>
        </>)} />
        {test?.models?.length > 0 && <div className="small" style={{ marginTop: 6 }}>Models offered: <span className="mono">{test.models.join(", ")}</span></div>}
        {test?.notes?.map((n: string) => <div key={n} className="alert warn small" style={{ marginTop: 6 }}>{n}</div>)}
      </Panel>
      <div>
        <Panel title="Queue" actions={<button className="btn small" onClick={load}>Refresh</button>}>
          {s && <>
            <dl className="kv">
              <dt>State</dt><dd><Status state={whisperState(s.state)}>{s.state}</Status></dd>
              <dt>Queued / running</dt><dd>{s.queue.queued} / {s.queue.running}</dd>
              <dt>Completed</dt><dd>{s.queue.done}</dd>
              <dt>Failed</dt><dd>{s.queue.failed}</dd>
              <dt>Oldest waiting</dt><dd>{s.queue.oldest_pending ? ago(s.queue.oldest_pending) : "—"}</dd>
              <dt>Last success</dt><dd>{s.last_success_at ? fmtTime(s.last_success_at) : "—"}</dd>
              {s.paused_until && <><dt>Outage pause</dt><dd className="small">Service unreachable; next try {fmtTime(s.paused_until)} ({s.outage_failures} failed {s.outage_failures === 1 ? "try" : "tries"}). Queued recordings keep their attempts.</dd></>}
              {s.last_error && <><dt>Last error</dt><dd className="err small">{s.last_error}</dd></>}
            </dl>
            <div className="row" style={{ marginTop: 10 }}>
              <button className="btn" onClick={async () => { await run(() => post("/api/admin/integrations/whisper/requeue", {}), "Retrying queued jobs now"); load(); }}>Retry queued now</button>
              <button className="btn" onClick={async () => { await run(() => post("/api/admin/integrations/whisper/requeue", { failed_only: true }), "Failed jobs requeued"); load(); }}>Requeue failed</button>
            </div>
          </>}
        </Panel>
        <Panel title="Recent errors" flush>
          <table className="data">
            <thead><tr><th>Transmission</th><th>Status</th><th>Attempts</th><th>Error</th></tr></thead>
            <tbody>{s?.recent_errors.map((e: any) => <tr key={e.transmission_id}><td>#{e.transmission_id}</td><td>{e.status}</td><td>{e.attempts}</td><td className="small">{e.error}</td></tr>)}</tbody>
          </table>
          {!s?.recent_errors.length && <div className="empty">No errors.</div>}
        </Panel>
      </div>
    </div>
  );
}
