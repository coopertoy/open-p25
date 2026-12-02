import { Fragment, useCallback, useEffect, useState } from "react";
import { get, patch, post, put } from "../../api";
import { fmtTime } from "../../format";
import { Confirm, Modal, Panel, useAction } from "../../components/ui";

const SCOPE_HELP: Record<string, string> = {
  search: "Search and read transmissions, transcripts, directory, paging events, groups; download original audio",
  groups: "Create/edit traffic groups, address and case number, add/remove transmissions",
  export: "Create PDF/Excel/audio exports and download them",
  directory: "Rename talkgroups, set categories and radio aliases",
  admin: "HIGH IMPACT: protect/unprotect recordings, correct transcripts, delete traffic groups, requeue transcription, read system status and audit log",
};

export default function Mcp() {
  const [d, setD] = useState<any>(null);
  const [create, setCreate] = useState(false);
  const [secret, setSecret] = useState<{ name: string; token: string } | null>(null);
  const [confirm, setConfirm] = useState<any>(null);
  const { run, busy } = useAction();
  const load = useCallback(() => get("/api/admin/mcp/tokens").then(setD), []);
  useEffect(() => { load(); }, [load]);
  if (!d) return <div className="muted">Loading…</div>;
  return (
    <div>
      <h1>MCP Server</h1>
      <div className="grid2">
        <Panel title="Endpoint">
          <p className="small muted">Lets external MCP-compatible AI clients search and work with Open-P25 data using an access token. Open-P25 itself contains no AI assistant. Account management, settings, retention and deletion are never available through MCP. Every MCP call is recorded in the audit log with the token's name.</p>
          <dl className="kv">
            <dt>Status</dt><dd>{d.enabled ? <span className="ok">Enabled</span> : <span className="muted">Disabled</span>}</dd>
            <dt>Endpoint URL</dt><dd className="mono">{d.endpoint}</dd>
            <dt>Transport</dt><dd>Streamable HTTP · Authorization: Bearer &lt;token&gt;</dd>
          </dl>
          <div className="row" style={{ marginTop: 10 }}>
            <button className="btn" onClick={async () => { await run(() => put("/api/admin/settings", { values: { "mcp.enabled": !d.enabled } }), d.enabled ? "MCP disabled" : "MCP enabled"); load(); }}>{d.enabled ? "Disable MCP server" : "Enable MCP server"}</button>
          </div>
        </Panel>
        <Panel title="Scopes">
          <dl className="kv">{d.all_scopes.map((s: string) => <Fragment key={s}><dt className="mono">{s}</dt><dd>{SCOPE_HELP[s]}</dd></Fragment>)}</dl>
        </Panel>
      </div>
      <Panel flush title="Access tokens" actions={<button className="btn small primary" onClick={() => setCreate(true)}>Create token</button>}>
        <table className="data">
          <thead><tr><th>Name</th><th>Token prefix</th><th>Scopes</th><th>Created</th><th>Last used</th><th>Status</th><th></th></tr></thead>
          <tbody>{d.items.map((t: any) => (
            <tr key={t.id}>
              <td><b>{t.name}</b></td><td className="mono">{t.prefix}_…</td>
              <td>{t.scopes.map((s: string) => <span key={s} className={"badge " + (s === "admin" ? "warn" : "")} style={{ marginRight: 3 }}>{s}</span>)}</td>
              <td className="nowrap small">{fmtTime(t.created_at)} by {t.created_by}</td>
              <td className="nowrap small">{t.last_used_at ? fmtTime(t.last_used_at) : "Never"}</td>
              <td>{t.status === "active" ? <span className="badge ok">Active</span> : <span className="badge">Revoked</span>}</td>
              <td className="nowrap">{t.status === "active" && <>
                <button className="btn small" onClick={() => setConfirm({ kind: "rotate", t })}>Rotate</button>{" "}
                <ScopeEdit token={t} all={d.all_scopes} onSaved={load} />{" "}
                <button className="btn small danger" onClick={() => setConfirm({ kind: "revoke", t })}>Revoke</button>
              </>}</td>
            </tr>
          ))}</tbody>
        </table>
        {d.items.length === 0 && <div className="empty">No tokens.</div>}
      </Panel>
      {create && <CreateToken all={d.all_scopes} defaults={d.default_scopes} busy={busy} onClose={() => setCreate(false)}
        onCreate={async (name, scopes) => { const r = await run(() => post("/api/admin/mcp/tokens", { name, scopes })); if (r) { setCreate(false); setSecret({ name: r.name, token: r.token }); load(); } }} />}
      {secret && (
        <Modal title="Token created" onClose={() => setSecret(null)} footer={<button className="btn primary" onClick={() => setSecret(null)}>I have copied the token</button>}>
          <div className="alert warn">Copy this token now. It is stored only as a hash and cannot be shown again.</div>
          <div className="secret-box">{secret.token}</div>
          <div className="row" style={{ marginTop: 8 }}><button className="btn small" onClick={() => navigator.clipboard?.writeText(secret.token)}>Copy to clipboard</button></div>
          <p className="small muted" style={{ marginTop: 8 }}>Configure your MCP client with URL <span className="mono">{d.endpoint}</span> and header <span className="mono">Authorization: Bearer &lt;token&gt;</span>.</p>
        </Modal>
      )}
      {confirm && <Confirm danger={confirm.kind === "revoke"} title={confirm.kind === "revoke" ? "Revoke token" : "Rotate token"} confirmText={confirm.kind === "revoke" ? "Revoke" : "Rotate"}
        message={confirm.kind === "revoke" ? `Clients using "${confirm.t.name}" lose access immediately.` : `A new secret is issued for "${confirm.t.name}" with the same scopes; the current secret stops working immediately.`}
        onClose={() => setConfirm(null)} onConfirm={async () => {
          const c = confirm; setConfirm(null);
          const r = await run(() => post(`/api/admin/mcp/tokens/${c.t.id}/${c.kind}`));
          if (r && c.kind === "rotate") setSecret({ name: r.name, token: r.token });
          load();
        }} />}
    </div>
  );
}

function ScopeChecks({ all, value, onChange }: { all: string[]; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <div className="col">
      {all.map((s) => (
        <label key={s} className="check" style={{ alignItems: "flex-start" }}>
          <input type="checkbox" checked={value.includes(s)} onChange={(e) => onChange(e.target.checked ? [...value, s] : value.filter((x) => x !== s))} />
          <span><b className="mono">{s}</b> — <span className="small">{SCOPE_HELP[s]}</span></span>
        </label>
      ))}
    </div>
  );
}

function CreateToken({ all, defaults, onClose, onCreate, busy }: { all: string[]; defaults: string[]; onClose: () => void; onCreate: (n: string, s: string[]) => void; busy: boolean }) {
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>(defaults);
  return (
    <Modal title="Create MCP token" onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !name.trim()} onClick={() => onCreate(name, scopes)}>Create</button></>}>
      <label className="field">Name (identifies the client in the audit log)<input value={name} onChange={(e) => setName(e.target.value)} autoFocus /></label>
      <h3>Scopes</h3>
      <ScopeChecks all={all} value={scopes} onChange={setScopes} />
      <p className="small muted" style={{ marginTop: 8 }}>The default is full application access except the high-impact <b>admin</b> scope, which must be granted explicitly.</p>
    </Modal>
  );
}

function ScopeEdit({ token, all, onSaved }: { token: any; all: string[]; onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  const [scopes, setScopes] = useState<string[]>(token.scopes);
  const { run, busy } = useAction();
  return <>
    <button className="btn small" onClick={() => setOpen(true)}>Scopes</button>
    {open && <Modal title={`Scopes for ${token.name}`} onClose={() => setOpen(false)} footer={<><button className="btn" onClick={() => setOpen(false)}>Cancel</button>
      <button className="btn primary" disabled={busy} onClick={async () => { const r = await run(() => patch(`/api/admin/mcp/tokens/${token.id}`, { scopes }), "Scopes updated"); if (r) { setOpen(false); onSaved(); } }}>Save</button></>}>
      <ScopeChecks all={all} value={scopes} onChange={setScopes} />
    </Modal>}
  </>;
}
