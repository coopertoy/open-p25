import { useCallback, useEffect, useRef, useState } from "react";
import { get, post, put } from "../api";
import { useAuth } from "../auth";
import { fmtBytes, fmtDur, fmtFreq, fmtTime, localDayEndIso, localDayStartIso, radioLabel } from "../format";
import type { Talkgroup, Transmission } from "../types";
import { Modal, MultiSelect, Pager, Panel, useAction, useToast } from "../components/ui";

interface FilterForm {
  from: string; to: string; talkgroup_ids: number[]; radio: string; q: string; paging: boolean; group_id: string; case_number: string;
}
function activeCount(f: FilterForm): number {
  return [f.from, f.to, f.talkgroup_ids.length, f.radio, f.q, f.paging, f.group_id, f.case_number].filter(Boolean).length;
}

const EMPTY: FilterForm = { from: "", to: "", talkgroup_ids: [], radio: "", q: "", paging: false, group_id: "", case_number: "" };
const LIMIT = 50;
type Order = "desc" | "asc";
const ORDER_KEY = "op25.recall.order";

function toApi(f: FilterForm, extra: Record<string, any> = {}) {
  return {
    start: f.from ? localDayStartIso(f.from) : undefined,
    end: f.to ? localDayEndIso(f.to) : undefined,
    talkgroup_ids: f.talkgroup_ids.length ? f.talkgroup_ids : undefined,
    radio: f.radio || undefined,
    q: f.q || undefined,
    paging: f.paging || undefined,
    group_id: f.group_id ? Number(f.group_id) : undefined,
    case_number: f.case_number || undefined,
    ...extra,
  };
}

export default function Recall() {
  const { me } = useAuth();
  const isAdmin = !!me?.user.is_admin;
  const toast = useToast();
  const { run } = useAction();
  const [opts, setOpts] = useState<{ talkgroups: Talkgroup[]; groups: { id: number; title: string; case_number: string | null }[] } | null>(null);
  const [form, setForm] = useState<FilterForm>(EMPTY);
  const [applied, setApplied] = useState<FilterForm>(EMPTY);
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ total: number | null; items: Transmission[] }>({ total: null, items: [] });
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [detail, setDetail] = useState<number | null>(null);
  const [playing, setPlaying] = useState<Transmission | null>(null);
  const [continuous, setContinuous] = useState(false);
  const [showGroup, setShowGroup] = useState(false);
  const [exportsOpen, setExportsOpen] = useState(false);
  const [order, setOrderState] = useState<Order>(() => (localStorage.getItem(ORDER_KEY) === "asc" ? "asc" : "desc"));
  const audioRef = useRef<HTMLAudioElement>(null);
  // what is on screen, for continuous playback to follow along
  const viewRef = useRef({ items: [] as Transmission[], offset: 0, total: 0, order: "desc" as Order });
  // continuous playback always walks forward in time (oldest -> newest), whatever the list order is.
  // It fetches its own chronological batches with a keyset cursor, so it never depends on the page shown.
  const contRef = useRef({ on: false, run: 0, filters: {} as Record<string, any>, queue: [] as Transmission[], cursor: null as number | null, current: null as Transmission | null });

  const loadOpts = useCallback(() => get("/api/recall/options").then(setOpts).catch(() => {}), []);
  useEffect(() => { loadOpts(); }, [loadOpts]);

  const search = useCallback(async (f: FilterForm, off: number, ord: Order) => {
    setLoading(true);
    try {
      const r = await post<{ total: number; items: Transmission[] }>("/api/recall/search", { filters: toApi(f), limit: LIMIT, offset: off, order: ord });
      setData(r);
      return r;
    } catch (e: any) {
      toast(e.message, "err");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  const refresh = () => search(applied, offset, order);
  useEffect(() => { search(applied, offset, order); }, [applied, offset, order, search]);
  useEffect(() => { viewRef.current = { items: data.items, offset, total: data.total ?? 0, order }; }, [data, offset, order]);

  function setOrder(o: Order) { if (o === order) return; localStorage.setItem(ORDER_KEY, o); setOffset(0); setOrderState(o); }
  function apply() { stopContinuous(); setOffset(0); setSelected(new Set()); setApplied(form); if (narrow()) setFiltersOpen(false); }
  function reset() { stopContinuous(); setForm(EMPTY); setOffset(0); setApplied(EMPTY); }
  function showGroupOnly(groupId: number) {
    stopContinuous();
    const f = { ...EMPTY, group_id: String(groupId) };
    setForm(f); setOffset(0); setSelected(new Set()); setApplied(f);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  const [filtersOpen, setFiltersOpen] = useState(true);
  const narrow = () => window.matchMedia("(max-width: 760px)").matches;

  function play(t: Transmission) {
    contRef.current.current = t;
    setPlaying(t);
    const a = audioRef.current;
    if (a && t.audio_url) { a.src = t.audio_url; a.play().catch(() => {}); }
  }

  /** Play one call on its own (leaves continuous mode). */
  function playOne(t: Transmission) { stopContinuous(); play(t); }

  function stopContinuous() {
    const c = contRef.current;
    c.on = false; c.run++; c.queue = []; c.cursor = null;
    setContinuous(false);
  }

  /** Next chronological batch after the cursor (or the oldest calls when there is no cursor). */
  async function fetchForward(run: number): Promise<boolean> {
    const c = contRef.current;
    const r = await post<{ items: Transmission[] }>("/api/recall/search",
      { filters: c.filters, order: "asc", limit: LIMIT, count: false, after_id: c.cursor ?? undefined });
    if (run !== c.run) return false; // stopped or restarted meanwhile
    if (r.items.length) c.cursor = r.items[r.items.length - 1].id;
    c.queue.push(...r.items.filter((x) => x.audio_url));
    return r.items.length > 0;
  }

  /** Keep the list showing the call that is playing when playback runs off the current page. */
  function follow(prev: Transmission | null, next: Transmission) {
    const v = viewRef.current;
    if (v.items.some((x) => x.id === next.id)) return;
    if (!prev || !v.items.some((x) => x.id === prev.id)) return; // user is browsing elsewhere; leave them be
    if (v.order === "asc") { if (v.offset + LIMIT < v.total) setOffset(v.offset + LIMIT); else refresh(); }
    else if (v.offset > 0) setOffset(Math.max(0, v.offset - LIMIT));
    else refresh(); // newest page: pick up calls that arrived while playing
  }

  async function playNext() {
    const c = contRef.current;
    const run = c.run;
    try {
      while (!c.queue.length) {
        if (!(await fetchForward(run))) {
          if (run === c.run) { stopContinuous(); toast("Reached the newest call."); }
          return;
        }
      }
    } catch (e: any) {
      if (run === c.run) { stopContinuous(); toast(e.message, "err"); }
      return;
    }
    if (run !== c.run) return;
    const prev = c.current;
    const next = c.queue.shift()!;
    play(next);
    follow(prev, next);
  }

  /** Continuous playback, oldest to newest: from the oldest matching call, or forward from `from`. */
  function startContinuous(from?: Transmission) {
    stopContinuous();
    const c = contRef.current;
    c.on = true; c.filters = toApi(applied);
    setContinuous(true);
    if (from) {
      c.cursor = from.id;
      if (from.audio_url) { play(from); return; }
      playNext();
      return;
    }
    // show the start of the timeline: first page when oldest-first, last page when newest-first
    const v = viewRef.current;
    if (v.order === "asc") setOffset(0);
    else if (v.total > LIMIT) setOffset(Math.floor((v.total - 1) / LIMIT) * LIMIT);
    c.current = null;
    playNext();
  }

  function onEnded() { if (contRef.current.on) playNext(); }

  async function protect(on: boolean) {
    await run(() => post("/api/admin/recordings/protect", { transmission_ids: [...selected], protected: on }), on ? "Recordings protected" : "Protection removed");
    refresh();
  }

  const tgLabel = (t: Talkgroup) => `${t.name} (${t.tgid})`;

  return (
    <div className="main">
      <Panel title="Search transmissions" flush actions={
        <button type="button" className="btn small show-mobile" onClick={() => setFiltersOpen(!filtersOpen)} aria-expanded={filtersOpen}>
          {filtersOpen ? "Hide filters" : `Filters${activeCount(applied) ? ` (${activeCount(applied)})` : ""}`}
        </button>}>
        <form className={"filters" + (filtersOpen ? "" : " collapsed")} onSubmit={(e) => { e.preventDefault(); apply(); }}>
          <label className="field">From date<input type="date" value={form.from} onChange={(e) => setForm({ ...form, from: e.target.value })} /></label>
          <label className="field">To date<input type="date" value={form.to} onChange={(e) => setForm({ ...form, to: e.target.value })} /></label>
          <label className="field">Talkgroups
            <MultiSelect items={opts?.talkgroups || []} selected={form.talkgroup_ids} onChange={(ids) => setForm({ ...form, talkgroup_ids: ids })}
              label={tgLabel} group={(t) => t.category || "Uncategorized"} placeholder="All permitted" />
          </label>
          <label className="field">Radio ID or alias<input value={form.radio} onChange={(e) => setForm({ ...form, radio: e.target.value })} placeholder="e.g. 4501 or Engine 5" /></label>
          <label className="field" style={{ minWidth: 220 }}>Transcript contains<input type="search" value={form.q} onChange={(e) => setForm({ ...form, q: e.target.value })} placeholder='words, "exact phrase", OR' title='All words must match. Use "quotes" for an exact phrase and OR between words for either one, e.g. fire OR smoke.' /></label>
          <label className="field">Traffic group
            <select value={form.group_id} onChange={(e) => setForm({ ...form, group_id: e.target.value })}>
              <option value="">Any</option>
              {opts?.groups.map((g) => <option key={g.id} value={g.id}>{g.title}{g.case_number ? ` (${g.case_number})` : ""}</option>)}
            </select>
          </label>
          <label className="field">Case number<input value={form.case_number} onChange={(e) => setForm({ ...form, case_number: e.target.value })} /></label>
          <label className="check" style={{ paddingBottom: 6 }}><input type="checkbox" checked={form.paging} onChange={(e) => setForm({ ...form, paging: e.target.checked })} />Two-tone pages only</label>
          <div className="row" style={{ paddingBottom: 1 }}>
            <button className="btn primary" type="submit">Search</button>
            <button className="btn" type="button" onClick={reset}>Reset</button>
          </div>
        </form>
      </Panel>

      <div className="panel">
        <div className="player-bar">
          <audio ref={audioRef} controls onEnded={onEnded} onError={() => { if (contRef.current.on && contRef.current.current) playNext(); }} preload="none" />
          <div className="grow small">
            {playing ? <>{continuous && <span className="badge accent">Continuous ▸ newer</span>} <b>{playing.talkgroup}</b> · {radioLabel(playing)} · {fmtTime(playing.started_at)}</> : <span className="muted">Select a recording to play.</span>}
          </div>
          {continuous
            ? <button className="btn" onClick={() => { stopContinuous(); audioRef.current?.pause(); }}>Stop continuous play</button>
            : <button className="btn" disabled={!data.items.length} onClick={() => startContinuous()} title="Plays every matching call from the oldest to the newest, the way it was heard on the radio">Play results continuously</button>}
          <button className="btn" onClick={() => setExportsOpen(true)}>Export…</button>
        </div>
        {isAdmin && selected.size > 0 && (
          <div className="player-bar">
            <b>{selected.size} selected</b>
            <button className="btn small" onClick={() => setShowGroup(true)}>Add to traffic group…</button>
            <button className="btn small" onClick={() => protect(true)}>Protect</button>
            <button className="btn small" onClick={() => protect(false)}>Unprotect</button>
            <button className="btn small" onClick={() => setSelected(new Set())}>Clear selection</button>
          </div>
        )}
        <div className="results-bar small">
          <span className="muted">{data.total === null ? "" : `${data.total.toLocaleString()} result${data.total === 1 ? "" : "s"}`}</span>
          <span className="spacer" />
          <span className="muted">Sort</span>
          <div className="seg" role="group" aria-label="Sort order">
            <button type="button" className={order === "desc" ? "on" : ""} aria-pressed={order === "desc"} onClick={() => setOrder("desc")}>Newest first</button>
            <button type="button" className={order === "asc" ? "on" : ""} aria-pressed={order === "asc"} onClick={() => setOrder("asc")}>Oldest first</button>
          </div>
        </div>
        <div className="table-wrap">
          <table className="data recall-table">
            <thead>
              <tr>
                {isAdmin && <th style={{ width: 24 }}><input type="checkbox" aria-label="Select page"
                  checked={data.items.length > 0 && data.items.every((i) => selected.has(i.id))}
                  onChange={(e) => { const s = new Set(selected); data.items.forEach((i) => (e.target.checked ? s.add(i.id) : s.delete(i.id))); setSelected(s); }} /></th>}
                <th style={{ width: 76 }}></th><th>Time</th><th>System</th><th>Talkgroup</th><th>Radio</th><th className="right">Dur.</th><th>Transcript</th><th>Flags</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((t) => (
                <tr key={t.id} className={"clickable" + (playing?.id === t.id ? " active" : "")} onClick={() => setDetail(t.id)}>
                  {isAdmin && <td className="c-chk" onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={selected.has(t.id)} onChange={() => { const s = new Set(selected); s.has(t.id) ? s.delete(t.id) : s.add(t.id); setSelected(s); }} /></td>}
                  <td className="c-play" onClick={(e) => e.stopPropagation()}><div className="play-btns">
                    <button className="btn small" disabled={!t.audio_url} onClick={() => playOne(t)} aria-label="Play" title="Play this call">▶</button>
                    <button className="btn small" onClick={() => startContinuous(t)} aria-label="Play from here" title="Play from here: this call, then every newer call in order">▶▶</button>
                  </div></td>
                  <td className="c-time nowrap mono">{fmtTime(t.started_at)}</td>
                  <td className="c-sys nowrap">{t.system}</td>
                  <td className="c-tg">{t.talkgroup}{t.talkgroup !== String(t.tgid) && <span className="muted small"> {t.tgid}</span>}</td>
                  <td className="c-radio nowrap">{radioLabel(t)}</td>
                  <td className="c-dur right nowrap">{fmtDur(t.duration_ms)}</td>
                  <td className="c-tx transcript">{t.transcript || <span className="muted small">{t.transcript_status === "queued" || t.transcript_status === "running" ? "Transcription pending" : "—"}</span>}</td>
                  <td className="c-flags">
                    {t.paging?.map((p) => <span key={p.id} className={"badge " + (p.status === "recognized" ? "warn" : "")} title={`${p.tone_a_hz} / ${p.tone_b_hz} Hz`}>{p.definition || "Unknown tones"}</span>)}
                    {t.groups?.map((g) => <button type="button" key={g.id} className="badge accent badge-link" title={`Show all of “${g.title}”${g.address ? ` · ${g.address}` : ""}`} onClick={(e) => { e.stopPropagation(); showGroupOnly(g.id); }}>{g.case_number || g.title}</button>)}
                    {t.protected && <span className="badge ok">Protected</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!loading && data.items.length === 0 && <div className="empty">No transmissions match these filters.</div>}
          {loading && data.items.length === 0 && <div className="empty">Searching…</div>}
        </div>
        <Pager total={data.total} limit={LIMIT} offset={offset} onChange={setOffset} />
      </div>

      {detail !== null && <TransmissionDetail id={detail} isAdmin={isAdmin} onShowGroup={(gid) => { setDetail(null); showGroupOnly(gid); }} onClose={() => setDetail(null)} onChanged={refresh} onPlay={playOne} onPlayFrom={(t) => { setDetail(null); startContinuous(t); }} />}
      {showGroup && <AddToGroup ids={[...selected]} groups={opts?.groups || []} onClose={() => setShowGroup(false)} onDone={() => { setShowGroup(false); loadOpts(); refresh(); }} />}
      {exportsOpen && <ExportDialog filters={toApi(applied)} selected={[...selected]} onClose={() => setExportsOpen(false)} />}
    </div>
  );
}

function TransmissionDetail({ id, isAdmin, onShowGroup, onClose, onChanged, onPlay, onPlayFrom }: { id: number; isAdmin: boolean; onShowGroup: (groupId: number) => void; onClose: () => void; onChanged: () => void; onPlay: (t: Transmission) => void; onPlayFrom: (t: Transmission) => void }) {
  const [d, setD] = useState<any>(null);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const { run, busy } = useAction();
  const load = useCallback(() => get(`/api/recall/transmissions/${id}`).then((x) => { setD(x); setText(x.transcript || ""); }), [id]);
  useEffect(() => { load(); }, [load]);
  if (!d) return <Modal title="Transmission" onClose={onClose}><div className="muted">Loading…</div></Modal>;
  return (
    <Modal wide title={`Transmission #${d.id}`} onClose={onClose} footer={<>
      {d.audio_url && <a className="btn" href={`${d.audio_url}?download=1`}>Download original audio</a>}
      {isAdmin && <button className="btn" disabled={busy} onClick={async () => { await run(() => post("/api/admin/recordings/protect", { transmission_ids: [d.id], protected: !d.protected }), d.protected ? "Unprotected" : "Protected"); load(); onChanged(); }}>{d.protected ? "Unprotect" : "Protect recording"}</button>}
      {isAdmin && <button className="btn" disabled={busy} onClick={async () => { const r = await run(() => post(`/api/admin/transmissions/${d.id}/detect-tones`)); if (r) { load(); onChanged(); } }}>Re-run tone detection</button>}
      <button className="btn" onClick={() => onPlayFrom(d)} title="This call, then every newer call in order">Play from here</button>
      <button className="btn primary" onClick={() => onPlay(d)}>Play</button>
    </>}>
      <div className="detail-grid">
        <dl className="kv">
          <dt>Time</dt><dd>{fmtTime(d.started_at)}</dd>
          <dt>System</dt><dd>{d.system}</dd>
          <dt>Talkgroup</dt><dd>{d.talkgroup} ({d.tgid}){d.category ? ` · ${d.category}` : ""}</dd>
          <dt>Radio</dt><dd>{radioLabel(d)}{d.talker_alias ? ` · talker alias "${d.talker_alias}"` : ""}</dd>
          <dt>Duration</dt><dd>{fmtDur(d.duration_ms)}</dd>
          <dt>Frequency</dt><dd>{fmtFreq(d.frequency_hz)}</dd>
          <dt>Protected</dt><dd>{d.protected ? "Yes — excluded from automatic retention" : "No"}</dd>
          {d.original_audio && <><dt>Original audio</dt><dd className="small">{d.original_audio.content_type}, {fmtBytes(d.original_audio.size_bytes)}<br /><span className="mono">SHA-256 {d.original_audio.sha256.slice(0, 16)}…</span></dd></>}
        </dl>
        <div>
          <h3 style={{ marginTop: 0 }}>Traffic groups</h3>
          {d.groups.length ? d.groups.map((g: any) => <div key={g.id}>{g.title}{g.address ? ` · ${g.address}` : ""}{g.case_number ? ` · Case ${g.case_number}` : ""} <button type="button" className="btn link small" onClick={() => onShowGroup(g.id)}>Show all calls</button></div>) : <div className="muted">None</div>}
          <h3>Two-tone paging</h3>
          {d.paging.length ? d.paging.map((p: any) => <div key={p.id}>{p.definition || "Unknown tone pair"} — {p.tone_a_hz} Hz / {p.tone_b_hz} Hz</div>) : <div className="muted">No tones detected in this recording</div>}
          {d.paging_associations.length > 0 && <>
            <h3>Paging association</h3>
            {d.paging_associations.map((a: any) => <div key={a.paging_event_id} className="small">Page #{a.paging_event_id}: {a.associated ? "attached" : "not attached"} — {a.reason}</div>)}
          </>}
        </div>
      </div>
      <h3>Transcript {d.transcript_corrected && <span className="badge accent">Corrected by administrator</span>}</h3>
      {editing ? (
        <div className="col">
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={4} />
          <div className="row">
            <button className="btn primary" disabled={busy} onClick={async () => { const r = await run(() => put(`/api/admin/transcripts/${d.id}`, { text }), "Transcript saved"); if (r) { setEditing(false); load(); onChanged(); } }}>Save correction</button>
            <button className="btn" onClick={() => { setEditing(false); setText(d.transcript || ""); }}>Cancel</button>
            <span className="small muted">The original Whisper output is preserved.</span>
          </div>
        </div>
      ) : (
        <div className="row" style={{ alignItems: "flex-start" }}>
          <div className="grow">{d.transcript || <span className="muted">{d.transcript_status === "not_requested" ? "Not transcribed" : d.transcript_status === "failed" ? "Transcription failed" : "Transcription pending"}</span>}</div>
          {isAdmin && <button className="btn small" onClick={() => setEditing(true)}>Edit</button>}
        </div>
      )}
      {isAdmin && d.transcript_original !== undefined && d.transcript_corrected && (
        <div className="small muted" style={{ marginTop: 6 }}>Original Whisper output: {d.transcript_original || "(empty)"}</div>
      )}
      {isAdmin && d.transcript_revisions?.length > 0 && (
        <details style={{ marginTop: 6 }}><summary className="small">Correction history ({d.transcript_revisions.length})</summary>
          {d.transcript_revisions.map((r: any, i: number) => <div key={i} className="small" style={{ marginTop: 4 }}>{fmtTime(r.at)} by {r.actor}: "{r.text_before}" → "{r.text_after}"</div>)}
        </details>
      )}
      {isAdmin && d.raw_metadata && (
        <details style={{ marginTop: 8 }}><summary className="small">Source metadata from SDRTrunk</summary><pre className="json">{JSON.stringify(d.raw_metadata, null, 2)}</pre></details>
      )}
    </Modal>
  );
}

function AddToGroup({ ids, groups, onClose, onDone }: { ids: number[]; groups: { id: number; title: string; case_number: string | null }[]; onClose: () => void; onDone: () => void }) {
  const [mode, setMode] = useState<"existing" | "new">(groups.length ? "existing" : "new");
  const [gid, setGid] = useState<string>(groups[0] ? String(groups[0].id) : "");
  const [f, setF] = useState({ title: "", address: "", case_number: "", notes: "" });
  const { run, busy } = useAction();
  async function save() {
    const r = mode === "existing"
      ? await run(() => post(`/api/admin/groups/${gid}/transmissions`, { transmission_ids: ids }), "Added to traffic group")
      : await run(() => post("/api/admin/groups", { ...f, transmission_ids: ids }), "Traffic group created");
    if (r) onDone();
  }
  return (
    <Modal title={`Add ${ids.length} transmission(s) to a traffic group`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || (mode === "existing" ? !gid : !f.title.trim())} onClick={save}>Save</button>
    </>}>
      <div className="row" style={{ marginBottom: 10 }}>
        <label className="check"><input type="radio" checked={mode === "existing"} disabled={!groups.length} onChange={() => setMode("existing")} />Existing group</label>
        <label className="check"><input type="radio" checked={mode === "new"} onChange={() => setMode("new")} />New group</label>
      </div>
      {mode === "existing" ? (
        <label className="field">Group<select value={gid} onChange={(e) => setGid(e.target.value)}>{groups.map((g) => <option key={g.id} value={g.id}>{g.title}{g.case_number ? ` (${g.case_number})` : ""}</option>)}</select></label>
      ) : (
        <div className="form-grid">
          <label className="field">Title / label<input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} autoFocus /></label>
          <label className="field">Address (optional)<input value={f.address} onChange={(e) => setF({ ...f, address: e.target.value })} /></label>
          <label className="field">Case number (optional)<input value={f.case_number} onChange={(e) => setF({ ...f, case_number: e.target.value })} /></label>
          <label className="field" style={{ gridColumn: "1/-1" }}>Notes (optional)<textarea value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></label>
        </div>
      )}
    </Modal>
  );
}

export function ExportDialog({ filters, selected, onClose }: { filters: Record<string, any>; selected: number[]; onClose: () => void }) {
  const [kind, setKind] = useState("pdf");
  const [scope, setScope] = useState<"filters" | "selected">(selected.length ? "selected" : "filters");
  const [title, setTitle] = useState("Transmission Log");
  const [jobs, setJobs] = useState<any[]>([]);
  const { run, busy } = useAction();
  const load = useCallback(() => get("/api/exports").then((r) => setJobs(r.items)).catch(() => {}), []);
  useEffect(() => {
    load();
    const t = window.setInterval(load, 2500);
    return () => window.clearInterval(t);
  }, [load]);
  async function create() {
    const f = scope === "selected" ? { transmission_ids: selected } : filters;
    await run(() => post("/api/exports", { kind, filters: f, title }), "Export started");
    load();
  }
  return (
    <Modal wide title="Export" onClose={onClose}>
      <div className="form-grid">
        <label className="field">Format
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="pdf">PDF incident log</option>
            <option value="xlsx">Excel spreadsheet (full dataset)</option>
            <option value="audio">Original audio (ZIP with manifest)</option>
            <option value="combined_mp3">Combined MP3, oldest → newest + call index</option>
            <option value="bundle">Bundle: PDF + Excel + audio + combined MP3</option>
          </select>
        </label>
        <label className="field">Records
          <select value={scope} onChange={(e) => setScope(e.target.value as any)}>
            <option value="filters">All results matching the current filters</option>
            {selected.length > 0 && <option value="selected">Selected transmissions ({selected.length})</option>}
          </select>
        </label>
        <label className="field">Report title<input value={title} maxLength={150} onChange={(e) => setTitle(e.target.value)} /></label>
      </div>
      <div className="row" style={{ margin: "10px 0" }}>
        <button className="btn primary" disabled={busy} onClick={create}>Create export</button>
        <span className="small muted">{kind === "combined_mp3" || kind === "bundle"
          ? "The combined MP3 plays every call oldest to newest with a 1-second pause after each, has a chapter per call, and comes with an index of where each call starts. Original audio is never changed."
          : "Exports include exact timestamps. Audio files are byte-identical copies of the originals."}</span>
      </div>
      <table className="data">
        <thead><tr><th>Requested</th><th>Format</th><th>Status</th><th className="right">Rows</th><th className="right">Size</th><th></th></tr></thead>
        <tbody>
          {jobs.map((j) => (
            <tr key={j.id}>
              <td className="nowrap">{fmtTime(j.created_at)}</td>
              <td>{exportKindLabel(j.kind)}</td>
              <td>{j.status === "failed" ? <span className="err" title={j.error}>Failed: {j.error}</span> : j.status}</td>
              <td className="right">{j.row_count ?? "—"}</td>
              <td className="right">{fmtBytes(j.size_bytes)}</td>
              <td>{j.download_url && <a href={j.download_url}>Download</a>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {jobs.length === 0 && <div className="empty">No exports yet.</div>}
    </Modal>
  );
}

const KIND_LABELS: Record<string, string> = { pdf: "PDF", xlsx: "Excel", audio: "Audio ZIP", combined_mp3: "Combined MP3", bundle: "Bundle" };
export function exportKindLabel(kind: string): string { return KIND_LABELS[kind] || kind.toUpperCase(); }
