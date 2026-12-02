import { useCallback, useEffect, useState } from "react";
import { del, get, patch, post } from "../../api";
import { fmtTime, ago } from "../../format";
import type { Talkgroup } from "../../types";
import { Confirm, Modal, MultiSelect, Panel, useAction } from "../../components/ui";
import { useAuth } from "../../auth";

interface Account {
  id: number; username: string; kind: "user" | "device"; is_admin: boolean; can_scanner: boolean; can_recall: boolean;
  all_talkgroups: boolean; disabled: boolean; must_change_password: boolean; notes: string | null; talkgroup_ids: number[];
  profile_ids: number[]; default_profile_id: number | null; created_at: string; last_login_at: string | null;
  sessions: { id: number; created_at: string; last_seen_at: string; ip: string | null; user_agent: string | null; connected: boolean }[];
}

export default function Users({ kind }: { kind: "user" | "device" }) {
  const { me } = useAuth();
  const [items, setItems] = useState<Account[]>([]);
  const [tgs, setTgs] = useState<Talkgroup[]>([]);
  const [profiles, setProfiles] = useState<{ id: number; name: string }[]>([]);
  const [edit, setEdit] = useState<Account | "new" | null>(null);
  const [confirmRevokeAll, setConfirmRevokeAll] = useState(false);
  const { run } = useAction();
  const load = useCallback(() => get("/api/admin/users", { kind }).then((r) => setItems(r.items)), [kind]);
  useEffect(() => {
    load();
    get("/api/admin/talkgroups", { limit: 2000 }).then((r) => setTgs(r.items));
    get("/api/admin/profiles").then((r) => setProfiles(r.items));
  }, [load]);

  const isDevice = kind === "device";
  return (
    <div>
      <div className="row" style={{ marginBottom: 10 }}>
        <h1 style={{ margin: 0 }}>{isDevice ? "Dedicated Scanner Devices" : "Users"}</h1>
        <span className="spacer" />
        {!isDevice && <button className="btn danger" onClick={() => setConfirmRevokeAll(true)}>Revoke all sessions…</button>}
        <button className="btn primary" onClick={() => setEdit("new")}>{isDevice ? "Add device account" : "Add user"}</button>
      </div>
      {isDevice && <div className="alert info">A device account can be signed in on only one device at a time and opens directly into a locked scanner view. If it is active elsewhere, use <b>Release</b> to sign it out so it can be used on a new device. Sessions never expire on their own.</div>}
      <Panel flush>
        <table className="data">
          <thead><tr><th>Username</th>{!isDevice && <th>Access</th>}<th>Talkgroups</th><th>Profiles</th><th>Status</th><th>Last sign-in</th><th>{isDevice ? "Device" : "Sessions"}</th><th></th></tr></thead>
          <tbody>
            {items.map((u) => (
              <tr key={u.id} className="clickable" onClick={() => setEdit(u)}>
                <td><b>{u.username}</b>{u.is_admin && <span className="badge accent" style={{ marginLeft: 6 }}>Admin</span>}</td>
                {!isDevice && <td>{[u.is_admin && "Administration", (u.can_scanner || u.is_admin) && "Scanner", (u.can_recall || u.is_admin) && "Recall"].filter(Boolean).join(", ") || <span className="muted">None</span>}</td>}
                <td>{u.all_talkgroups || u.is_admin ? "All" : u.talkgroup_ids.length}</td>
                <td>{u.profile_ids.map((p) => profiles.find((x) => x.id === p)?.name).filter(Boolean).join(", ") || <span className="muted">—</span>}</td>
                <td>{u.disabled ? <span className="badge err">Disabled</span> : <span className="badge ok">Active</span>}{u.must_change_password && <span className="badge warn" style={{ marginLeft: 4 }}>Must change password</span>}</td>
                <td className="nowrap">{u.last_login_at ? fmtTime(u.last_login_at) : "Never"}</td>
                <td className="nowrap">
                  {isDevice
                    ? u.sessions.length ? <span><span className={"dot " + (u.sessions[0].connected ? "ok" : "warn")} />{u.sessions[0].connected ? "Online" : `Signed in, seen ${ago(u.sessions[0].last_seen_at)}`}</span> : <span className="muted">Not signed in</span>
                    : `${u.sessions.length} (${u.sessions.filter((s) => s.connected).length} online)`}
                </td>
                <td onClick={(e) => e.stopPropagation()}>
                  {isDevice && u.sessions.length > 0 && <button className="btn small" onClick={async () => { await run(() => post(`/api/admin/users/${u.id}/revoke-sessions`), "Device released"); load(); }}>Release</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {items.length === 0 && <div className="empty">None yet.</div>}
      </Panel>
      {edit && <UserEditor kind={kind} account={edit === "new" ? null : edit} tgs={tgs} profiles={profiles} selfId={me!.user.id}
        onClose={() => setEdit(null)} onSaved={() => { load(); }} />}
      {confirmRevokeAll && <Confirm danger title="Revoke all sessions" confirmText="Revoke all"
        message="Every signed-in user and device (except you) will be signed out immediately, including connected PWA clients. Dedicated devices will need to sign in again."
        onClose={() => setConfirmRevokeAll(false)} onConfirm={async () => { setConfirmRevokeAll(false); await run(() => post("/api/admin/sessions/revoke-all"), "All other sessions revoked"); load(); }} />}
    </div>
  );
}

function UserEditor({ kind, account, tgs, profiles, selfId, onClose, onSaved }: {
  kind: "user" | "device"; account: Account | null; tgs: Talkgroup[]; profiles: { id: number; name: string }[]; selfId: number;
  onClose: () => void; onSaved: () => void;
}) {
  const isNew = !account;
  const isDevice = kind === "device";
  const [f, setF] = useState({
    username: account?.username || "", password: "", is_admin: account?.is_admin || false,
    can_scanner: account ? account.can_scanner : true, can_recall: account?.can_recall || false,
    all_talkgroups: account?.all_talkgroups || false, disabled: account?.disabled || false,
    must_change_password: account ? account.must_change_password : !isDevice,
    talkgroup_ids: account?.talkgroup_ids || [], profile_ids: account?.profile_ids || [],
    default_profile_id: account?.default_profile_id ?? null as number | null, notes: account?.notes || "",
  });
  const [reset, setReset] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const { run, busy } = useAction();

  async function save() {
    const body: any = { ...f };
    if (!isNew) delete body.password;
    if (isNew) body.kind = kind;
    if (!body.notes) body.notes = null;
    if (body.default_profile_id !== null && !body.profile_ids.includes(body.default_profile_id)) body.default_profile_id = null;
    const r = await run(() => (isNew ? post("/api/admin/users", body) : patch(`/api/admin/users/${account!.id}`, body)), isNew ? "Account created" : "Account updated");
    if (r) { onSaved(); onClose(); }
  }

  return (
    <Modal wide title={isNew ? (isDevice ? "New device account" : "New user") : `Edit ${account!.username}`} onClose={onClose} footer={<>
      {!isNew && account!.id !== selfId && <button className="btn danger" onClick={() => setConfirmDelete(true)}>Delete…</button>}
      <span className="spacer" />
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy} onClick={save}>{isNew ? "Create" : "Save"}</button>
    </>}>
      <div className="form-grid">
        <label className="field">Username<input value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} autoComplete="off" /></label>
        {isNew && <label className="field">Initial password<input type="password" autoComplete="new-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>}
      </div>
      <h3>Access</h3>
      <div className="row" style={{ gap: 16 }}>
        {!isDevice && <label className="check"><input type="checkbox" checked={f.is_admin} disabled={account?.id === selfId} onChange={(e) => setF({ ...f, is_admin: e.target.checked })} />Administrator (full control)</label>}
        <label className="check"><input type="checkbox" checked={f.can_scanner} onChange={(e) => setF({ ...f, can_scanner: e.target.checked })} />Scanner</label>
        {!isDevice && <label className="check"><input type="checkbox" checked={f.can_recall} onChange={(e) => setF({ ...f, can_recall: e.target.checked })} />Recall</label>}
        <label className="check"><input type="checkbox" checked={f.disabled} disabled={account?.id === selfId} onChange={(e) => setF({ ...f, disabled: e.target.checked })} />Disabled (signs out immediately)</label>
        {!isDevice && <label className="check"><input type="checkbox" checked={f.must_change_password} onChange={(e) => setF({ ...f, must_change_password: e.target.checked })} />Must change password at next sign-in</label>}
      </div>
      <h3>Permitted talkgroups</h3>
      <div className="row">
        <label className="check"><input type="checkbox" checked={f.all_talkgroups || f.is_admin} disabled={f.is_admin} onChange={(e) => setF({ ...f, all_talkgroups: e.target.checked })} />All talkgroups (including ones discovered later)</label>
        {!(f.all_talkgroups || f.is_admin) && (
          <MultiSelect items={tgs} selected={f.talkgroup_ids} onChange={(ids) => setF({ ...f, talkgroup_ids: ids })}
            label={(t) => `${t.name} (${t.tgid})`} group={(t) => t.category || "Uncategorized"} placeholder="None selected" />
        )}
      </div>
      <p className="small muted" style={{ marginTop: 4 }}>Talkgroup permissions apply to Scanner, Recall, audio playback and exports.</p>
      <h3>Scanner profiles</h3>
      <div className="row">
        <MultiSelect items={profiles} selected={f.profile_ids} onChange={(ids) => setF({ ...f, profile_ids: ids })} label={(p) => p.name} placeholder="No profiles assigned" />
        <label className="field">{isDevice ? "Profile used by this device" : "Default profile"}
          <select value={f.default_profile_id ?? ""} onChange={(e) => setF({ ...f, default_profile_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">{isDevice ? "First assigned" : "None"}</option>
            {profiles.filter((p) => f.profile_ids.includes(p.id)).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
      </div>
      <label className="field" style={{ marginTop: 10 }}>Notes<textarea value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} rows={2} /></label>

      {!isNew && (
        <>
          <h3>Reset password</h3>
          <div className="row">
            <input type="password" placeholder="New password" autoComplete="new-password" value={reset} onChange={(e) => setReset(e.target.value)} />
            <button className="btn" disabled={!reset || busy} onClick={async () => { const r = await run(() => post(`/api/admin/users/${account!.id}/password`, { password: reset, must_change_password: !isDevice, revoke_sessions: true }), "Password reset; sessions signed out"); if (r) { setReset(""); onSaved(); } }}>Set password</button>
            <span className="small muted">Signs the account out everywhere.</span>
          </div>
          <h3>Sessions</h3>
          {account!.sessions.length === 0 ? <div className="muted">Not signed in anywhere.</div> : (
            <table className="data">
              <thead><tr><th>Signed in</th><th>Last seen</th><th>Address</th><th>Browser</th><th></th></tr></thead>
              <tbody>{account!.sessions.map((s) => (
                <tr key={s.id}><td className="nowrap">{fmtTime(s.created_at)}</td><td className="nowrap">{s.connected ? <span className="ok">Online</span> : ago(s.last_seen_at)}</td><td>{s.ip}</td><td className="small">{s.user_agent?.slice(0, 80)}</td>
                  <td><button className="btn small" onClick={async () => { await run(() => del(`/api/admin/sessions/${s.id}`), "Session revoked"); onSaved(); onClose(); }}>Revoke</button></td></tr>
              ))}</tbody>
            </table>
          )}
        </>
      )}
      {confirmDelete && <Confirm danger title="Delete account" confirmText="Delete" requireText={account!.username}
        message={<>Permanently delete <b>{account!.username}</b>? Recordings and audit history are kept.</>}
        onClose={() => setConfirmDelete(false)} onConfirm={async () => { const r = await run(() => del(`/api/admin/users/${account!.id}`), "Account deleted"); if (r) { onSaved(); onClose(); } }} />}
    </Modal>
  );
}
