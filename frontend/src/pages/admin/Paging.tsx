import { useCallback, useEffect, useState } from "react";
import { del, get, patch, post, put } from "../../api";
import { fmtDur, fmtTime, radioLabel } from "../../format";
import type { PagingEvent } from "../../types";
import { Confirm, Modal, MultiSelect, Pager, Panel, Tabs, useAction } from "../../components/ui";
import { SettingsForm } from "./SettingsForm";

type Tone = { id: number; name: string; tone_a_hz: number; tone_b_hz: number; tolerance_hz: number; notify_admins: boolean; flag: boolean; protect_audio: boolean; enabled: boolean; notes: string | null };
type RGroup = { id: number; name: string; description: string | null; ranges: { start: number; end: number }[] };

export default function Paging() {
  const [tab, setTab] = useState<"events" | "unknown" | "tones" | "groups" | "settings">("events");
  const [monitored, setMonitored] = useState<number | null>(null);
  const [enabled, setEnabled] = useState(true);
  useEffect(() => {
    get("/api/admin/talkgroups", { limit: 2000 }).then((r) => setMonitored(r.items.filter((t: any) => t.tone_monitor).length));
    get("/api/admin/settings").then((r) => setEnabled(!!r.values["tones.enabled"]));
  }, [tab]);
  return (
    <div>
      <h1>Two-Tone Paging</h1>
      {!enabled && <div className="alert warn small">Two-tone detection is switched off (Detection &amp; association tab).</div>}
      {enabled && monitored === 0 && <div className="alert warn small">No talkgroup is monitored for two-tone pages, so none can be detected. Open <b>Detection &amp; association</b> to turn monitoring on.</div>}
      <Tabs value={tab} onChange={setTab} tabs={[["events", "Recognized pages"], ["unknown", "Unknown tones (review)"], ["tones", "Tone pairs"], ["groups", "Radio ID groups"], ["settings", "Detection & association"]]} />
      {tab === "events" && <Events status="recognized" />}
      {tab === "unknown" && <Events status="unknown" />}
      {tab === "tones" && <Tones />}
      {tab === "groups" && <RadioGroups />}
      {tab === "settings" && <PagingSettings />}
    </div>
  );
}

function Events({ status }: { status: "recognized" | "unknown" }) {
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ total: number; items: PagingEvent[] }>({ total: 0, items: [] });
  const [open, setOpen] = useState<number | null>(null);
  const load = useCallback(() => get("/api/admin/paging", { status, limit: 50, offset }).then(setData), [status, offset]);
  useEffect(() => { load(); }, [load]);
  return (
    <Panel flush>
      {status === "unknown" && <div className="alert info" style={{ margin: 10 }}>Unknown tone pairs are logged for review only: they do not notify anyone and never create a tone pair automatically. Open one to listen and, if appropriate, save it as a known tone pair.</div>}
      <table className="data">
        <thead><tr><th>Detected</th><th>Talkgroup</th><th>Tone pair</th><th>Tone A</th><th>Tone B</th><th>Status</th></tr></thead>
        <tbody>{data.items.map((e) => (
          <tr key={e.id} className="clickable" onClick={() => setOpen(e.id)}>
            <td className="nowrap">{fmtTime(e.detected_at)}</td><td>{e.talkgroup}</td>
            <td>{e.definition || <span className="muted">Unknown</span>}</td>
            <td className="mono">{e.tone_a_hz} Hz · {e.tone_a_ms} ms</td><td className="mono">{e.tone_b_hz} Hz · {e.tone_b_ms} ms</td>
            <td>{e.flagged && <span className="badge warn">Flagged</span>} {e.reviewed ? <span className="badge ok">Reviewed</span> : <span className="badge">New</span>} {e.notified && <span className="badge accent">Admins notified</span>}</td>
          </tr>
        ))}</tbody>
      </table>
      {data.items.length === 0 && <div className="empty">No events.</div>}
      <Pager total={data.total} limit={50} offset={offset} onChange={setOffset} />
      {open && <EventDetail id={open} onClose={() => setOpen(null)} onChanged={load} />}
    </Panel>
  );
}

function EventDetail({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const [d, setD] = useState<any>(null);
  const [notes, setNotes] = useState("");
  const [makeDef, setMakeDef] = useState(false);
  const { run, busy } = useAction();
  const load = useCallback(() => get(`/api/admin/paging/${id}`).then((x) => { setD(x); setNotes(x.notes || ""); }), [id]);
  useEffect(() => { load(); }, [load]);
  if (!d) return <Modal title="Paging event" onClose={onClose}><div className="muted">Loading…</div></Modal>;
  const upd = async (body: any) => { await run(() => patch(`/api/admin/paging/${id}`, body), "Saved"); load(); onChanged(); };
  return (
    <Modal wide title={`Paging event #${d.id}`} onClose={onClose} footer={<>
      {d.status === "unknown" && <button className="btn" onClick={() => setMakeDef(true)}>Save as known tone pair…</button>}
      <button className="btn" onClick={() => upd({ flagged: !d.flagged })}>{d.flagged ? "Remove flag" : "Flag"}</button>
      <button className="btn primary" onClick={() => upd({ reviewed: !d.reviewed, notes })}>{d.reviewed ? "Mark not reviewed" : "Mark reviewed"}</button>
    </>}>
      <dl className="kv">
        <dt>Detected</dt><dd>{fmtTime(d.detected_at)}</dd>
        <dt>Talkgroup</dt><dd>{d.talkgroup}</dd>
        <dt>Tones</dt><dd className="mono">A {d.tone_a_hz} Hz ({d.tone_a_ms} ms) → B {d.tone_b_hz} Hz ({d.tone_b_ms} ms)</dd>
        <dt>Tone pair</dt><dd>{d.definition || "Unknown (not configured)"}</dd>
        <dt>Window</dt><dd>{d.preroll_s}s before · {d.postroll_s}s after</dd>
        <dt>Association rule</dt><dd>{d.association_rule ? (d.association_rule.group_ids.length ? `Radio ID groups #${d.association_rule.group_ids.join(", #")}` : `No radio ID groups: default "${d.association_rule.unrestricted_default}"`) + (d.association_rule.same_talkgroup_only ? ", same talkgroup only" : ", same system") : "Not applied (unknown tones)"}</dd>
      </dl>
      <h3>Tone audio</h3>
      <div className="row"><audio controls src={d.transmission.audio_url} preload="none" /><span className="small muted">{d.transmission.protected ? "Recording protected" : "Recording not protected"}</span></div>
      <h3>Nearby traffic ({d.associations.filter((a: any) => a.associated).length} attached)</h3>
      <table className="data">
        <thead><tr><th>Time</th><th>Radio</th><th className="right">Dur.</th><th>Attached</th><th>Reason</th><th></th></tr></thead>
        <tbody>{d.associations.map((a: any) => (
          <tr key={a.transmission.id}>
            <td className="nowrap">{fmtTime(a.transmission.started_at)}</td><td>{radioLabel(a.transmission)}</td><td className="right">{fmtDur(a.transmission.duration_ms)}</td>
            <td>{a.associated ? <span className="badge ok">Yes</span> : <span className="badge">No</span>}</td><td className="small">{a.reason}</td>
            <td><audio controls src={a.transmission.audio_url} preload="none" style={{ width: 180 }} /></td>
          </tr>
        ))}</tbody>
      </table>
      {d.associations.length === 0 && <div className="muted small">No other transmissions in the window.</div>}
      <label className="field" style={{ marginTop: 10 }}>Notes<textarea value={notes} onChange={(e) => setNotes(e.target.value)} onBlur={() => notes !== (d.notes || "") && upd({ notes })} /></label>
      {makeDef && <ToneEditor initial={{ name: "", tone_a_hz: d.tone_a_hz, tone_b_hz: d.tone_b_hz }} onClose={() => setMakeDef(false)} busy={busy}
        onSave={async (body) => { const r = await run(() => post(`/api/admin/paging/${id}/create-definition`, body), "Tone pair saved"); if (r) { setMakeDef(false); load(); onChanged(); } }} />}
    </Modal>
  );
}

function ToneEditor({ initial, onClose, onSave, busy }: { initial: Partial<Tone>; onClose: () => void; onSave: (t: any) => void; busy: boolean }) {
  const [f, setF] = useState<any>({ name: "", tone_a_hz: 0, tone_b_hz: 0, tolerance_hz: 10, notify_admins: true, flag: true, protect_audio: true, enabled: true, notes: "", ...initial });
  return (
    <Modal title={initial.id ? "Edit tone pair" : "New tone pair"} onClose={onClose} footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !f.name} onClick={() => onSave({ ...f, tone_a_hz: Number(f.tone_a_hz), tone_b_hz: Number(f.tone_b_hz), tolerance_hz: Number(f.tolerance_hz), notes: f.notes || null })}>Save</button></>}>
      <div className="form-grid">
        <label className="field">Name (e.g. agency or station)<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} autoFocus /></label>
        <label className="field">Tone A (Hz)<input type="number" step="0.1" value={f.tone_a_hz} onChange={(e) => setF({ ...f, tone_a_hz: e.target.value })} /></label>
        <label className="field">Tone B (Hz)<input type="number" step="0.1" value={f.tone_b_hz} onChange={(e) => setF({ ...f, tone_b_hz: e.target.value })} /></label>
        <label className="field">Match tolerance (± Hz)<input type="number" step="0.5" value={f.tolerance_hz} onChange={(e) => setF({ ...f, tolerance_hz: e.target.value })} /></label>
      </div>
      <h3>When recognized</h3>
      <div className="col">
        <label className="check"><input type="checkbox" checked disabled />Log the event and identify the tone pair (always)</label>
        <label className="check"><input type="checkbox" checked={f.flag} onChange={(e) => setF({ ...f, flag: e.target.checked })} />Flag the event</label>
        <label className="check"><input type="checkbox" checked={f.protect_audio} onChange={(e) => setF({ ...f, protect_audio: e.target.checked })} />Preserve audio (protect the tone recording and attached traffic from retention)</label>
        <label className="check"><input type="checkbox" checked={f.notify_admins} onChange={(e) => setF({ ...f, notify_admins: e.target.checked })} />Notify administrators</label>
        <label className="check"><input type="checkbox" checked={f.enabled} onChange={(e) => setF({ ...f, enabled: e.target.checked })} />Enabled</label>
      </div>
      <label className="field" style={{ marginTop: 8 }}>Notes<textarea value={f.notes || ""} onChange={(e) => setF({ ...f, notes: e.target.value })} rows={2} /></label>
    </Modal>
  );
}

function Tones() {
  const [items, setItems] = useState<Tone[]>([]);
  const [edit, setEdit] = useState<Tone | "new" | null>(null);
  const [confirm, setConfirm] = useState<Tone | null>(null);
  const { run, busy } = useAction();
  const load = useCallback(() => get("/api/admin/tones").then((r) => setItems(r.items)), []);
  useEffect(() => { load(); }, [load]);
  return (
    <Panel flush title="Known tone pairs" actions={<button className="btn small primary" onClick={() => setEdit("new")}>Add tone pair</button>}>
      <table className="data">
        <thead><tr><th>Name</th><th>Tone A</th><th>Tone B</th><th>Tolerance</th><th>Actions</th><th>Enabled</th><th></th></tr></thead>
        <tbody>{items.map((t) => (
          <tr key={t.id} className="clickable" onClick={() => setEdit(t)}>
            <td><b>{t.name}</b></td><td className="mono">{t.tone_a_hz} Hz</td><td className="mono">{t.tone_b_hz} Hz</td><td>±{t.tolerance_hz} Hz</td>
            <td className="small">{["log", t.flag && "flag", t.protect_audio && "preserve audio", t.notify_admins && "notify admins"].filter(Boolean).join(", ")}</td>
            <td>{t.enabled ? "Yes" : "No"}</td>
            <td onClick={(e) => e.stopPropagation()}><button className="btn small danger" onClick={() => setConfirm(t)}>Delete</button></td>
          </tr>
        ))}</tbody>
      </table>
      {items.length === 0 && <div className="empty">No tone pairs configured. Detected tones will be logged as unknown for review.</div>}
      {edit && <ToneEditor initial={edit === "new" ? {} : edit} busy={busy} onClose={() => setEdit(null)}
        onSave={async (body) => { const r = await run(() => (edit === "new" ? post("/api/admin/tones", body) : put(`/api/admin/tones/${edit.id}`, body)), "Tone pair saved"); if (r) { setEdit(null); load(); } }} />}
      {confirm && <Confirm danger title="Delete tone pair" confirmText="Delete" message={`Delete "${confirm.name}"? Past events keep their detected frequencies.`}
        onClose={() => setConfirm(null)} onConfirm={async () => { setConfirm(null); await run(() => del(`/api/admin/tones/${confirm.id}`), "Deleted"); load(); }} />}
    </Panel>
  );
}

function parseRanges(s: string): { start: number; end: number }[] {
  return s.split(/[\n,]/).map((x) => x.trim()).filter(Boolean).map((x) => {
    const m = x.match(/^(\d+)\s*(?:-\s*(\d+))?$/);
    if (!m) throw new Error(`Invalid range "${x}" — use 1234 or 1000-1999`);
    return { start: Number(m[1]), end: Number(m[2] ?? m[1]) };
  });
}

function RadioGroups() {
  const [items, setItems] = useState<RGroup[]>([]);
  const [edit, setEdit] = useState<RGroup | "new" | null>(null);
  const [f, setF] = useState({ name: "", description: "", ranges: "" });
  const { run, busy } = useAction();
  const load = useCallback(() => get("/api/admin/radio-groups").then((r) => setItems(r.items)), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (edit && edit !== "new") setF({ name: edit.name, description: edit.description || "", ranges: edit.ranges.map((r) => (r.start === r.end ? `${r.start}` : `${r.start}-${r.end}`)).join("\n") });
    else setF({ name: "", description: "", ranges: "" });
  }, [edit]);
  async function save() {
    const r = await run(async () => {
      const body = { name: f.name, description: f.description || null, ranges: parseRanges(f.ranges) };
      return edit === "new" ? post("/api/admin/radio-groups", body) : put(`/api/admin/radio-groups/${(edit as RGroup).id}`, body);
    }, "Radio ID group saved");
    if (r) { setEdit(null); load(); }
  }
  return (
    <Panel flush title="Radio ID groups (paging association)" actions={<button className="btn small primary" onClick={() => setEdit("new")}>Add group</button>}>
      <p className="small muted" style={{ padding: "8px 10px 0" }}>Radio ID groups decide which nearby transmissions are attached to a recognized page. They never change recordings or hide anything from Recall. Select which groups apply under "Detection &amp; association".</p>
      <table className="data">
        <thead><tr><th>Name</th><th>Radio IDs</th><th>Description</th><th></th></tr></thead>
        <tbody>{items.map((g) => (
          <tr key={g.id} className="clickable" onClick={() => setEdit(g)}>
            <td><b>{g.name}</b></td><td className="mono small">{g.ranges.map((r) => (r.start === r.end ? r.start : `${r.start}–${r.end}`)).join(", ")}</td><td>{g.description}</td>
            <td onClick={(e) => e.stopPropagation()}><button className="btn small danger" onClick={async () => { await run(() => del(`/api/admin/radio-groups/${g.id}`), "Deleted"); load(); }}>Delete</button></td>
          </tr>
        ))}</tbody>
      </table>
      {items.length === 0 && <div className="empty">No radio ID groups.</div>}
      {edit && (
        <Modal title={edit === "new" ? "New radio ID group" : `Edit ${edit.name}`} onClose={() => setEdit(null)} footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>Save</button></>}>
          <div className="col">
            <label className="field">Name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
            <label className="field">Description<input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></label>
            <label className="field">Radio IDs — one per line or comma-separated; ranges as 1000-1999<textarea className="mono" rows={6} value={f.ranges} onChange={(e) => setF({ ...f, ranges: e.target.value })} /></label>
          </div>
        </Modal>
      )}
    </Panel>
  );
}

function MonitoredTalkgroups() {
  const [tgs, setTgs] = useState<{ id: number; tone_monitor: boolean }[] | null>(null);
  const { run, busy } = useAction();
  const load = useCallback(() => get("/api/admin/talkgroups", { limit: 2000 }).then((r) => setTgs(r.items)), []);
  useEffect(() => { load(); }, [load]);
  if (!tgs) return null;
  const on = tgs.filter((t) => t.tone_monitor).length;
  const setAll = async (value: boolean) => {
    await run(() => post("/api/admin/talkgroups/bulk", { ids: tgs.map((t) => t.id), tone_monitor: value }),
      value ? "Tone detection turned on for all talkgroups" : "Tone detection turned off for all talkgroups");
    load();
  };
  return (
    <Panel title="Monitored talkgroups">
      {on === 0
        ? <div className="alert warn small">No talkgroup has two-tone detection switched on, so no pages can be detected. Turn it on below, or per talkgroup under Systems &amp; Talkgroups (“Two-tone” column).</div>
        : <p className="small"><b>{on}</b> of {tgs.length} talkgroups are checked for two-tone pages.</p>}
      <div className="row wrap" style={{ marginTop: 8 }}>
        <button className="btn small" disabled={busy || on === tgs.length || !tgs.length} onClick={() => setAll(true)}>Turn on for all {tgs.length}</button>
        <button className="btn small" disabled={busy || on === 0} onClick={() => setAll(false)}>Turn off for all</button>
      </div>
      <SettingsForm fields={[
        { key: "tones.monitor_new_talkgroups", label: "Check newly heard talkgroups automatically", type: "bool", help: "Applies to talkgroups heard for the first time from now on." },
      ]} />
      <p className="small muted">Only recordings received while a talkgroup is monitored are analysed. To check older recordings, open one in Recall and choose “Re-run tone detection”.</p>
    </Panel>
  );
}

function PagingSettings() {
  const [groups, setGroups] = useState<RGroup[]>([]);
  const [sel, setSel] = useState<number[] | null>(null);
  const { run } = useAction();
  useEffect(() => {
    get("/api/admin/radio-groups").then((r) => setGroups(r.items));
    get("/api/admin/settings").then((r) => setSel(r.values["tones.association_group_ids"] || []));
  }, []);
  return (
    <div className="grid2">
      <div>
      <MonitoredTalkgroups />
      <Panel title="Detection">
        <p className="small muted">Detection runs only on talkgroups with <b>Two-tone</b> ticked (Systems &amp; Talkgroups). Analysis reads a decoded copy; original recordings are never modified.</p>
        <SettingsForm fields={[
          { key: "tones.enabled", label: "Two-tone detection", type: "bool" },
          { key: "tones.min_tone_a_ms", label: "Minimum first tone (ms)", type: "number" },
          { key: "tones.min_tone_b_ms", label: "Minimum second tone (ms)", type: "number" },
          { key: "tones.preroll_seconds", label: "Pre-roll (seconds)", type: "number", help: "Traffic this long before the tones is considered for attachment." },
          { key: "tones.postroll_seconds", label: "Post-roll (seconds)", type: "number", help: "Traffic this long after the tones is considered for attachment." },
        ]} />
      </Panel>
      </div>
      <Panel title="Traffic association">
        <p className="small muted">The page and its tone audio are always recorded. Additional traffic in the pre/post-roll window is attached only when it matches these rules; every decision is stored with its reason.</p>
        <div className="form-row">
          <div className="lbl">Radio ID groups</div>
          <div>
            {sel && <MultiSelect items={groups} selected={sel} onChange={setSel} label={(g) => g.name} placeholder="No restriction" />}
            <div className="row" style={{ marginTop: 6 }}><button className="btn small" onClick={() => run(() => put("/api/admin/settings", { values: { "tones.association_group_ids": sel } }), "Saved")}>Save groups</button></div>
            <div className="help">Only transmissions from radios in these groups are attached.</div>
          </div>
        </div>
        <SettingsForm fields={[
          { key: "tones.unrestricted_default", label: "When no groups are selected", type: "select", options: [["none", "Attach no additional traffic"], ["all", "Attach all traffic in the window"]] },
          { key: "tones.association_same_talkgroup_only", label: "Same talkgroup only", type: "bool", help: "When off, traffic on any talkgroup of the same radio system is considered." },
        ]} />
      </Panel>
    </div>
  );
}
