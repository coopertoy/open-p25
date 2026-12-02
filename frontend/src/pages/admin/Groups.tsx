import { useCallback, useEffect, useState } from "react";
import { del, get, patch, post } from "../../api";
import { fmtDur, fmtTime, radioLabel } from "../../format";
import type { Transmission } from "../../types";
import { Confirm, Modal, Pager, Panel, useAction } from "../../components/ui";
import { ExportDialog } from "../Recall";

interface Group { id: number; title: string; address: string | null; case_number: string | null; notes: string | null; created_by: string; created_at: string; updated_by: string | null; updated_at: string; transmission_count: number }

export default function Groups() {
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ total: number; items: Group[] }>({ total: 0, items: [] });
  const [open, setOpen] = useState<Group | "new" | null>(null);
  const load = useCallback(() => get("/api/recall/groups", { q, limit: 50, offset }).then(setData), [q, offset]);
  useEffect(() => { load(); }, [load]);
  return (
    <div>
      <div className="row" style={{ marginBottom: 10 }}>
        <h1 style={{ margin: 0 }}>Traffic Groups</h1><span className="spacer" />
        <button className="btn primary" onClick={() => setOpen("new")}>New group</button>
      </div>
      <p className="small muted">Groups are created manually — select transmissions in Recall and choose "Add to traffic group". Open-P25 never groups traffic automatically.</p>
      <Panel flush>
        <div className="filters"><input type="search" placeholder="Search title, address or case number" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} style={{ width: 320 }} /></div>
        <table className="data">
          <thead><tr><th>Title</th><th>Address</th><th>Case number</th><th className="right">Transmissions</th><th>Updated</th></tr></thead>
          <tbody>{data.items.map((g) => (
            <tr key={g.id} className="clickable" onClick={() => setOpen(g)}>
              <td><b>{g.title}</b></td><td>{g.address}</td><td>{g.case_number}</td><td className="right">{g.transmission_count}</td>
              <td className="nowrap small">{fmtTime(g.updated_at)} by {g.updated_by}</td>
            </tr>
          ))}</tbody>
        </table>
        {data.items.length === 0 && <div className="empty">No traffic groups.</div>}
        <Pager total={data.total} limit={50} offset={offset} onChange={setOffset} />
      </Panel>
      {open && <GroupEditor group={open === "new" ? null : open} onClose={() => setOpen(null)} onSaved={load} />}
    </div>
  );
}

function GroupEditor({ group, onClose, onSaved }: { group: Group | null; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState({ title: group?.title || "", address: group?.address || "", case_number: group?.case_number || "", notes: group?.notes || "" });
  const [tx, setTx] = useState<{ total: number; items: Transmission[] }>({ total: 0, items: [] });
  const [offset, setOffset] = useState(0);
  const [confirm, setConfirm] = useState(false);
  const [exporting, setExporting] = useState(false);
  const { run, busy } = useAction();
  const loadTx = useCallback(() => {
    if (group) post("/api/recall/search", { filters: { group_id: group.id }, limit: 50, offset, order: "asc" }).then(setTx);
  }, [group, offset]);
  useEffect(() => { loadTx(); }, [loadTx]);
  async function save() {
    const r = await run(() => (group ? patch(`/api/admin/groups/${group.id}`, f) : post("/api/admin/groups", f)), "Group saved");
    if (r) { onSaved(); if (!group) onClose(); }
  }
  return (
    <Modal wide title={group ? group.title : "New traffic group"} onClose={onClose} footer={<>
      {group && <button className="btn danger" onClick={() => setConfirm(true)}>Delete group…</button>}
      {group && <button className="btn" onClick={() => setExporting(true)}>Export…</button>}
      <span className="spacer" /><button className="btn" onClick={onClose}>Close</button>
      <button className="btn primary" disabled={busy || !f.title.trim()} onClick={save}>Save</button>
    </>}>
      <div className="form-grid">
        <label className="field">Title / label<input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></label>
        <label className="field">Address<input value={f.address} onChange={(e) => setF({ ...f, address: e.target.value })} /></label>
        <label className="field">Case number<input value={f.case_number} onChange={(e) => setF({ ...f, case_number: e.target.value })} /></label>
      </div>
      <label className="field" style={{ marginTop: 8 }}>Notes<textarea value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} rows={2} /></label>
      {group && <>
        <div className="small muted" style={{ marginTop: 6 }}>Created {fmtTime(group.created_at)} by {group.created_by} · updated {fmtTime(group.updated_at)} by {group.updated_by}</div>
        <h3>Transmissions ({tx.total})</h3>
        <table className="data">
          <thead><tr><th>Time</th><th>Talkgroup</th><th>Radio</th><th className="right">Dur.</th><th>Transcript</th><th></th><th></th></tr></thead>
          <tbody>{tx.items.map((t) => (
            <tr key={t.id}>
              <td className="nowrap">{fmtTime(t.started_at)}</td><td>{t.talkgroup}</td><td>{radioLabel(t)}</td><td className="right">{fmtDur(t.duration_ms)}</td>
              <td className="transcript">{t.transcript}</td>
              <td><audio controls preload="none" src={t.audio_url || undefined} style={{ width: 160 }} /></td>
              <td><button className="btn small" onClick={async () => { await run(() => post(`/api/admin/groups/${group.id}/transmissions/remove`, { transmission_ids: [t.id] }), "Removed from group"); loadTx(); onSaved(); }}>Remove</button></td>
            </tr>
          ))}</tbody>
        </table>
        <Pager total={tx.total} limit={50} offset={offset} onChange={setOffset} />
      </>}
      {confirm && <Confirm danger title="Delete traffic group" confirmText="Delete" message="The group, its address and case number are deleted. The recordings themselves are kept."
        onClose={() => setConfirm(false)} onConfirm={async () => { const r = await run(() => del(`/api/admin/groups/${group!.id}`), "Group deleted"); if (r) { onSaved(); onClose(); } }} />}
      {exporting && <ExportDialog filters={{ group_id: group!.id }} selected={[]} onClose={() => setExporting(false)} />}
    </Modal>
  );
}
