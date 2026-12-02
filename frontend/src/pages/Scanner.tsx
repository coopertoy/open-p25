import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { get, put } from "../api";
import { fmtDur, fmtTime, radioLabel, ago } from "../format";
import { live, LiveState } from "../live";
import type { Talkgroup, Transmission } from "../types";
import { useToast } from "../components/ui";

interface Profile { id: number; name: string; description: string | null; talkgroup_ids: number[] }
interface Config {
  talkgroups: Talkgroup[];
  categories: { id: number; name: string }[];
  profiles: Profile[];
  default_profile_id: number | null;
  state: { profile_id?: number; talkgroup_ids?: number[]; volume?: number; listening?: boolean };
  device: boolean;
}

const HISTORY = 25;
const MAX_QUEUE = 100;

export default function Scanner({ device = false }: { device?: boolean }) {
  const toast = useToast();
  const [cfg, setCfg] = useState<Config | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number[]>([]);
  const [tgOpen, setTgOpen] = useState<boolean | null>(null); // null = automatic (open until something is selected)
  const [profileId, setProfileId] = useState<number | null>(null);
  const [history, setHistory] = useState<Transmission[]>([]);
  const [current, setCurrent] = useState<Transmission | null>(null);
  const [queueLen, setQueueLen] = useState(0);
  const [listening, setListening] = useState(false);
  const [needsTap, setNeedsTap] = useState(false);
  const [volume, setVolume] = useState(1);
  const [conn, setConn] = useState<LiveState>(live.state);
  const [lastCall, setLastCall] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [, tick] = useState(0);

  const audioRef = useRef<HTMLAudioElement>(null);
  const queue = useRef<Transmission[]>([]);
  const listeningRef = useRef(false);
  const playingRef = useRef(false);
  const loaded = useRef(false);
  const currentId = useRef<number | null>(null);

  // ---- load configuration
  const load = useCallback(async () => {
    try {
      const c = await get<Config>("/api/scanner/config");
      setCfg(c);
      const permitted = new Set(c.talkgroups.map((t) => t.id));
      let pid = c.state.profile_id ?? c.default_profile_id ?? (device ? c.profiles[0]?.id ?? null : null);
      if (pid !== null && !c.profiles.some((p) => p.id === pid)) pid = c.profiles[0]?.id ?? null;
      let ids: number[];
      if (device) {
        const p = c.profiles.find((x) => x.id === pid);
        ids = p ? p.talkgroup_ids : c.talkgroups.map((t) => t.id);
      } else {
        ids = (c.state.talkgroup_ids ?? []).filter((x) => permitted.has(x));
      }
      setProfileId(pid);
      setSelected(ids);
      if (c.state.volume !== undefined) setVolume(c.state.volume);
      loaded.current = true;
      if (device) startListening(true);
    } catch (e: any) {
      setError(e.message);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [device]);

  useEffect(() => { load(); }, [load]);

  // ---- live connection
  useEffect(() => {
    const offState = live.onState(setConn);
    const off = live.on((msg) => {
      if (msg.type === "hello") setLastCall(msg.data.last_call_at);
      if (msg.type === "permissions_changed") load();
      if (msg.type === "transmission") {
        const tx: Transmission = msg.data;
        setLastCall(tx.started_at);
        setHistory((h) => (h.some((x) => x.id === tx.id) ? h : [tx, ...h].slice(0, HISTORY)));
        if (listeningRef.current && tx.audio_url) enqueue(tx);
      }
      if (msg.type === "transcript") {
        const { id, transcript } = msg.data;
        setHistory((h) => h.map((x) => (x.id === id ? { ...x, transcript } : x)));
        setCurrent((c) => (c && c.id === id ? { ...c, transcript } : c));
      }
    });
    return () => { off(); offState(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load]);

  // ---- subscription + history follow selection
  useEffect(() => {
    if (!loaded.current) return;
    live.subscribe(selected);
    if (selected.length === 0) { setHistory([]); return; }
    get<{ items: Transmission[] }>("/api/scanner/recent", { talkgroup_ids: selected.join(","), limit: HISTORY })
      .then((r) => setHistory(r.items))
      .catch(() => {});
    const sel = new Set(selected);
    queue.current = queue.current.filter((t) => sel.has(t.talkgroup_id));
    setQueueLen(queue.current.length);
  }, [selected]);

  // ---- persist state (debounced)
  useEffect(() => {
    if (!loaded.current) return;
    const t = window.setTimeout(() => {
      put("/api/scanner/state", { profile_id: profileId, talkgroup_ids: selected, volume, listening }).catch(() => {});
    }, 800);
    return () => window.clearTimeout(t);
  }, [selected, profileId, volume, listening]);

  useEffect(() => { if (audioRef.current) audioRef.current.volume = volume; }, [volume]);
  useEffect(() => { const t = window.setInterval(() => tick((x) => x + 1), 15000); return () => window.clearInterval(t); }, []);

  // ---- wake lock (dedicated devices / while listening)
  useEffect(() => {
    if (!listening || !("wakeLock" in navigator)) return;
    let lock: any = null;
    const acquire = async () => { try { lock = await (navigator as any).wakeLock.request("screen"); } catch { /* not permitted */ } };
    acquire();
    const vis = () => { if (document.visibilityState === "visible") acquire(); };
    document.addEventListener("visibilitychange", vis);
    return () => { document.removeEventListener("visibilitychange", vis); lock?.release?.(); };
  }, [listening]);

  // ---- playback queue (automatic, one at a time)
  function enqueue(tx: Transmission) {
    if (queue.current.some((q) => q.id === tx.id) || currentId.current === tx.id) return;
    queue.current.push(tx);
    if (queue.current.length > MAX_QUEUE) queue.current.shift();
    setQueueLen(queue.current.length);
    if (!playingRef.current) playNext();
  }

  function playNext() {
    const a = audioRef.current;
    const next = queue.current.shift();
    setQueueLen(queue.current.length);
    if (!a || !next || !next.audio_url) {
      playingRef.current = false;
      currentId.current = null;
      setCurrent(null);
      return;
    }
    playingRef.current = true;
    currentId.current = next.id;
    setCurrent(next);
    a.src = next.audio_url;
    a.play().catch((err) => {
      if (err?.name === "NotAllowedError") {
        // autoplay blocked: keep the item, ask for a tap
        queue.current.unshift(next);
        setQueueLen(queue.current.length);
        playingRef.current = false;
        setNeedsTap(true);
      } else {
        window.setTimeout(playNext, 300);
      }
    });
  }

  function startListening(auto = false) {
    const a = audioRef.current;
    listeningRef.current = true;
    setListening(true);
    setNeedsTap(false);
    if (a) {
      // unlock audio output with a user gesture where required
      a.muted = false;
      if (!auto) a.play().catch(() => {});
    }
    if (!playingRef.current && queue.current.length) playNext();
    if (auto) {
      // probe autoplay permission
      const probe = new Audio();
      probe.muted = false;
      probe.src = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";
      probe.play().catch((err) => { if (err?.name === "NotAllowedError") setNeedsTap(true); });
    }
  }

  function stopListening() {
    listeningRef.current = false;
    setListening(false);
    queue.current = [];
    setQueueLen(0);
    playingRef.current = false;
    setCurrent(null);
    audioRef.current?.pause();
  }

  function chooseProfile(pid: number | null) {
    setProfileId(pid);
    if (pid === null || !cfg) return;
    const p = cfg.profiles.find((x) => x.id === pid);
    if (p) setSelected(p.talkgroup_ids);
  }

  function toggle(id: number) {
    setProfileId(null);
    setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  }

  const grouped = useMemo(() => {
    const out: [string, Talkgroup[]][] = [];
    if (!cfg) return out;
    const q = filter.toLowerCase();
    for (const t of cfg.talkgroups) {
      if (q && !t.name.toLowerCase().includes(q) && !String(t.tgid).includes(q)) continue;
      const cat = t.category || "Uncategorized";
      const last = out[out.length - 1];
      if (last && last[0] === cat) last[1].push(t);
      else out.push([cat, [t]]);
    }
    return out;
  }, [cfg, filter]);

  if (error) return <div className="main"><div className="alert err">{error}</div></div>;
  if (!cfg) return <div className="main muted">Loading scanner…</div>;

  const sel = new Set(selected);
  const listOpen = tgOpen ?? selected.length === 0;
  const connText = conn === "open" ? "Connected" : conn === "connecting" ? "Connecting…" : "Disconnected — reconnecting";

  return (
    <div className="scanner">
      <audio ref={audioRef} onEnded={playNext} onError={() => window.setTimeout(playNext, 300)} preload="auto" />
      <div className={"side" + (listOpen ? "" : " collapsed")}>
        <div className="side-head">
          <button type="button" className="btn tg-toggle show-mobile" aria-expanded={listOpen} onClick={() => setTgOpen(!listOpen)}>
            <span>Talkgroups · {selected.length} of {cfg.talkgroups.length}</span><span aria-hidden>{listOpen ? "▲" : "▼"}</span>
          </button>
          {cfg.profiles.length > 0 && (
            <label className="field">Profile
              <select value={profileId ?? ""} onChange={(e) => chooseProfile(e.target.value ? Number(e.target.value) : null)}>
                {!device && <option value="">Custom selection</option>}
                {cfg.profiles.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </label>
          )}
          {!device && (
            <div className="row">
              <input type="search" className="grow" style={{ minWidth: 0, width: 100 }} placeholder="Find talkgroup" value={filter} onChange={(e) => setFilter(e.target.value)} />
              <button className="btn small" onClick={() => { setProfileId(null); setSelected(cfg.talkgroups.map((t) => t.id)); }}>All</button>
              <button className="btn small" onClick={() => { setProfileId(null); setSelected([]); }}>None</button>
            </div>
          )}
          <div className="small muted hide-mobile">{selected.length} of {cfg.talkgroups.length} talkgroups monitored</div>
        </div>
        <div className="tg-list">
          {cfg.talkgroups.length === 0 && <div className="empty">No talkgroups are assigned to this account. Ask your administrator.</div>}
          {grouped.map(([cat, tgs]) => (
            <div key={cat}>
              <div className="tg-cat">{cat}</div>
              {tgs.map((t) => (
                <label key={t.id} className="tg-item" title={`${t.system} · TG ${t.tgid}`}>
                  <input type="checkbox" checked={sel.has(t.id)} disabled={device} onChange={() => toggle(t.id)} />
                  <span>{t.name}</span>
                  <span className="id">{t.tgid}</span>
                </label>
              ))}
            </div>
          ))}
        </div>
      </div>

      <div className="center">
        <div className={"nowplaying" + (current ? "" : " idle")}>
          <div>
            <div className="tg">{current ? current.talkgroup : listening ? "Listening…" : "Scanner stopped"}</div>
            <div className="meta">
              {current
                ? <>{radioLabel(current)} · {fmtTime(current.started_at, false)} · {fmtDur(current.duration_ms)} · {current.system}</>
                : listening ? "Waiting for transmissions on the selected talkgroups." : "Press Start to hear live audio."}
            </div>
          </div>
          <div className="row">
            {listening
              ? <button className="btn" onClick={stopListening}>Stop</button>
              : <button className="btn primary" onClick={() => startListening()} disabled={selected.length === 0}>Start listening</button>}
            <label className="row small muted" title="Volume">Vol
              <input type="range" min={0} max={1} step={0.05} value={volume} onChange={(e) => setVolume(Number(e.target.value))} style={{ width: 90 }} />
            </label>
          </div>
          <div className="transcript">{current?.transcript ? <span>{current.transcript}</span> : current ? <span className="muted small">Transcript pending</span> : null}</div>
        </div>

        <div className="history">
          <table className="data">
            <thead><tr><th>Time</th><th>Talkgroup</th><th>Radio</th><th className="right">Dur.</th><th className="hide-mobile">Transcript</th></tr></thead>
            <tbody>
              {history.map((t) => (
                <tr key={t.id} className={current?.id === t.id ? "active" : ""}>
                  <td className="nowrap mono">{fmtTime(t.started_at, false)}</td>
                  <td>{t.talkgroup}{t.paging?.length ? <span className="badge warn" style={{ marginLeft: 6 }}>Page</span> : null}
                    {t.transcript && <div className="show-mobile small muted mobile-transcript">{t.transcript}</div>}</td>
                  <td className="nowrap">{radioLabel(t)}</td>
                  <td className="right nowrap">{fmtDur(t.duration_ms)}</td>
                  <td className="transcript hide-mobile">{t.transcript || <span className="muted">—</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {history.length === 0 && <div className="empty">{selected.length ? "No recent activity on the selected talkgroups." : "Select talkgroups or a profile to begin."}</div>}
        </div>

        <div className="statusbar">
          <span><span className={"dot " + (conn === "open" ? "ok" : conn === "connecting" ? "warn" : "err")} />{connText}</span>
          <span>Last call received: {ago(lastCall)}</span>
          <span>{queueLen > 0 ? `${queueLen} waiting to play` : "Queue empty"}</span>
          {conn !== "open" && <button className="btn small" onClick={() => { live.reconnectNow(); toast("Reconnecting…"); }}>Reconnect now</button>}
        </div>
      </div>

      {needsTap && (
        <div className="device-overlay">
          <button className="btn primary" onClick={() => startListening()}>Tap to start scanner audio</button>
        </div>
      )}
    </div>
  );
}
