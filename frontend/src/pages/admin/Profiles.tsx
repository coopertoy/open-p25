import { useCallback, useEffect, useState } from "react";
import { del, get, patch, post } from "../../api";
import type { Talkgroup } from "../../types";
import { Confirm, Modal, MultiSelect, Panel, useAction } from "../../components/ui";

interface Profile { id: number; name: string; description: string | null; talkgroup_ids: number[]; assigned: { id: number; username: string; kind: string }[] }

export default function Profiles() {
  const [items, setItems] = useState<Profile[]>([]);
  const [tgs, setTgs] = useState<Talkgroup[]>([]);
  const [edit, setEdit] = useState<Profile | "new" | null>(null);
  const load = useCallback(() => get("/api/admin/profiles").then((r) => setItems(r.items)), []);
  useEffect(() => { load(); get("/api/admin/talkgroups", { limit: 2000 }).then((r) => setTgs(r.items)); }, [load]);
  return (
    <div>
      <div className="row" style={{ marginBottom: 10 }}>
        <h1 style={{ margin: 0 }}>Scanner Profiles</h1><span className="spacer" />
        <button className="btn primary" onClick={() => setEdit("new")}>New profile</button>
      </div>
      <p className="muted small">Profiles are saved talkgroup selections. Assign them to users and devices under Users / Dedicated Devices. Users can choose among their assigned profiles but cannot edit them. A profile only ever plays talkgroups the account is permitted to hear.</p>
      <Panel flush>
        <table className="data">
          <thead><tr><th>Name</th><th>Description</th><th>Talkgroups</th><th>Assigned to</th></tr></thead>
          <tbody>{items.map((p) => (
            <tr key={p.id} className="clickable" onClick={() => setEdit(p)}>
              <td><b>{p.name}</b></td><td>{p.description}</td><td>{p.talkgroup_ids.length}</td>
              <td>{p.assigned.map((a) => a.username).join(", ") || <span className="muted">Nobody</span>}</td>
            </tr>
          ))}</tbody>
        </table>
        {items.length === 0 && <div className="empty">No profiles yet.</div>}
      </Panel>
      {edit && <ProfileEditor profile={edit === "new" ? null : edit} tgs={tgs} onClose={() => setEdit(null)} onSaved={load} />}
    </div>
  );
}

function ProfileEditor({ profile, tgs, onClose, onSaved }: { profile: Profile | null; tgs: Talkgroup[]; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState({ name: profile?.name || "", description: profile?.description || "", talkgroup_ids: profile?.talkgroup_ids || [] });
  const [confirm, setConfirm] = useState(false);
  const { run, busy } = useAction();
  async function save() {
    const r = await run(() => (profile ? patch(`/api/admin/profiles/${profile.id}`, f) : post("/api/admin/profiles", f)), "Profile saved");
    if (r) { onSaved(); onClose(); }
  }
  const sel = new Set(f.talkgroup_ids);
  return (
    <Modal wide title={profile ? `Edit profile: ${profile.name}` : "New profile"} onClose={onClose} footer={<>
      {profile && <button className="btn danger" onClick={() => setConfirm(true)}>Delete…</button>}<span className="spacer" />
      <button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !f.name.trim()} onClick={save}>Save</button>
    </>}>
      <div className="form-grid">
        <label className="field">Name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
        <label className="field">Description<input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></label>
      </div>
      <h3>Talkgroups ({f.talkgroup_ids.length})</h3>
      <MultiSelect items={tgs} selected={f.talkgroup_ids} onChange={(ids) => setF({ ...f, talkgroup_ids: ids })} label={(t) => `${t.name} (${t.tgid})`} group={(t) => t.category || "Uncategorized"} placeholder="Choose talkgroups" />
      <div className="small" style={{ marginTop: 8 }}>{tgs.filter((t) => sel.has(t.id)).map((t) => t.name).join(", ")}</div>
      {confirm && <Confirm danger title="Delete profile" message={`Delete "${profile!.name}"? Accounts using it fall back to their other assigned profiles.`} confirmText="Delete"
        onClose={() => setConfirm(false)} onConfirm={async () => { const r = await run(() => del(`/api/admin/profiles/${profile!.id}`), "Profile deleted"); if (r) { onSaved(); onClose(); } }} />}
    </Modal>
  );
}
