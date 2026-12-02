export type LiveState = "connecting" | "open" | "closed";
type Handler = (msg: any) => void;

/** WebSocket client with automatic reconnect (works through Cloudflare Tunnel). */
export class LiveClient {
  private ws: WebSocket | null = null;
  private handlers = new Set<Handler>();
  private stateHandlers = new Set<(s: LiveState) => void>();
  private retry = 0;
  private timer: number | null = null;
  private ping: number | null = null;
  private stopped = false;
  private pending: any[] = [];
  state: LiveState = "closed";
  subscription: number[] = [];
  adminFeed = false;

  start() {
    this.stopped = false;
    this.connect();
    window.addEventListener("online", this.onOnline);
    document.addEventListener("visibilitychange", this.onVisible);
  }

  stop() {
    this.stopped = true;
    window.removeEventListener("online", this.onOnline);
    document.removeEventListener("visibilitychange", this.onVisible);
    if (this.timer) window.clearTimeout(this.timer);
    if (this.ping) window.clearInterval(this.ping);
    this.ws?.close();
    this.ws = null;
  }

  private onOnline = () => { if (this.state !== "open") this.reconnectNow(); };
  private onVisible = () => { if (document.visibilityState === "visible" && this.state !== "open") this.reconnectNow(); };

  reconnectNow() {
    if (this.timer) window.clearTimeout(this.timer);
    this.retry = 0;
    this.connect();
  }

  private setState(s: LiveState) {
    this.state = s;
    this.stateHandlers.forEach((h) => h(s));
  }

  private connect() {
    if (this.stopped) return;
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) return;
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    this.setState("connecting");
    const ws = new WebSocket(`${proto}//${location.host}/api/live`);
    this.ws = ws;
    ws.onopen = () => {
      this.retry = 0;
      this.setState("open");
      this.sendRaw({ type: "subscribe", talkgroup_ids: this.subscription });
      if (this.adminFeed) this.sendRaw({ type: "admin_feed", on: true });
      this.pending.splice(0).forEach((m) => this.sendRaw(m));
      if (this.ping) window.clearInterval(this.ping);
      this.ping = window.setInterval(() => this.sendRaw({ type: "ping" }), 25000);
    };
    ws.onmessage = (ev) => {
      let msg: any;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (msg.type === "revoked") window.dispatchEvent(new CustomEvent("op25:unauthorized"));
      this.handlers.forEach((h) => h(msg));
    };
    ws.onclose = (ev) => {
      if (this.ping) window.clearInterval(this.ping);
      this.setState("closed");
      if (ev.code === 4401) { window.dispatchEvent(new CustomEvent("op25:unauthorized")); return; }
      if (this.stopped) return;
      const delay = Math.min(30000, 1000 * 2 ** Math.min(this.retry++, 5)) + Math.random() * 500;
      this.timer = window.setTimeout(() => this.connect(), delay);
    };
    ws.onerror = () => ws.close();
  }

  private sendRaw(msg: any) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  subscribe(ids: number[]) {
    this.subscription = ids;
    this.sendRaw({ type: "subscribe", talkgroup_ids: ids });
  }

  setAdminFeed(on: boolean) {
    this.adminFeed = on;
    this.sendRaw({ type: "admin_feed", on });
  }

  on(h: Handler) { this.handlers.add(h); return () => { this.handlers.delete(h); }; }
  onState(h: (s: LiveState) => void) { this.stateHandlers.add(h); h(this.state); return () => { this.stateHandlers.delete(h); }; }
}

export const live = new LiveClient();
