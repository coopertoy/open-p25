import { FormEvent, useEffect, useState } from "react";
import { post, put } from "../api";
import { applyTheme, useAuth } from "../auth";
import { Panel, useAction } from "../components/ui";

function urlB64ToUint8(base64: string) {
  const pad = "=".repeat((4 - (base64.length % 4)) % 4);
  const raw = atob((base64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
}

export function notificationSupport(): { supported: boolean; reason?: string } {
  if (!("Notification" in window)) {
    const ios = /iPhone|iPad|iPod/.test(navigator.userAgent);
    return { supported: false, reason: ios ? "On iPhone/iPad, notifications require iOS 16.4 or later and the app must be added to the Home Screen (Share → Add to Home Screen) and opened from there." : "This browser does not support web notifications." };
  }
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return { supported: false, reason: "This browser cannot receive background push notifications. Notifications only appear while the app is open." };
  if (!window.isSecureContext) return { supported: false, reason: "Notifications require HTTPS (use the Cloudflare Tunnel address)." };
  return { supported: true };
}

export async function enableNotifications(vapid: string): Promise<string> {
  const perm = await Notification.requestPermission();
  if (perm !== "granted") throw new Error("Notification permission was not granted. You can change this in your browser's site settings.");
  const reg = await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlB64ToUint8(vapid) });
  const j = sub.toJSON();
  await post("/api/push/subscribe", { endpoint: j.endpoint, keys: j.keys });
  return "Notifications enabled on this device.";
}

export function NotificationPanel() {
  const { me } = useAuth();
  const { run, busy } = useAction();
  const support = notificationSupport();
  const [perm, setPerm] = useState(typeof Notification !== "undefined" ? Notification.permission : "unsupported");
  return (
    <Panel title="Notifications on this device">
      <p className="small muted">Which events notify you is set by your administrator. Delivery depends on your browser and operating system and is not guaranteed — for example, a device that is off, offline or has notifications blocked will not receive them.</p>
      {!support.supported ? <div className="alert warn">{support.reason}</div> : (
        <div className="row">
          <span>Browser permission: <b>{perm === "granted" ? "Allowed" : perm === "denied" ? "Blocked" : "Not yet requested"}</b></span>
          {perm === "denied"
            ? <span className="small muted">Notifications are blocked for this site. Re-enable them in the browser's site settings.</span>
            : <button className="btn" disabled={busy || !me?.vapid_public_key} onClick={async () => { await run(() => enableNotifications(me!.vapid_public_key), "Notifications enabled"); setPerm(Notification.permission); }}>
                {perm === "granted" ? "Re-register this device" : "Enable notifications"}
              </button>}
        </div>
      )}
    </Panel>
  );
}

export default function Account({ forced = false }: { forced?: boolean }) {
  const { me, refresh } = useAuth();
  const { run, busy } = useAction();
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [theme, setTheme] = useState(me?.user.theme || "system");
  useEffect(() => { if (me) setTheme(me.user.theme); }, [me]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (next !== confirm) { await run(async () => { throw new Error("The new passwords do not match."); }); return; }
    const ok = await run(() => post("/api/auth/password", { current_password: cur, new_password: next }), "Password changed");
    if (ok) { setCur(""); setNext(""); setConfirm(""); refresh(); }
  }

  return (
    <div className="main" style={{ maxWidth: 760 }}>
      {forced && <div className="alert warn">Your administrator requires you to choose a new password before continuing.</div>}
      {!forced && (
        <Panel title="Appearance">
          <div className="row">
            <label className="field">Theme
              <select value={theme} onChange={async (e) => { const t = e.target.value as any; setTheme(t); applyTheme(t); await put("/api/auth/theme", { theme: t }); }}>
                <option value="system">Match system</option><option value="light">Light</option><option value="dark">Dark</option>
              </select>
            </label>
          </div>
        </Panel>
      )}
      {me?.user.kind !== "device" && (
        <Panel title="Change password">
          <form onSubmit={submit} className="col" style={{ maxWidth: 320 }}>
            <label className="field">Current password<input type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} required /></label>
            <label className="field">New password<input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} required /></label>
            <label className="field">Confirm new password<input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required /></label>
            <div><button className="btn primary" disabled={busy}>Change password</button></div>
          </form>
        </Panel>
      )}
      {!forced && <NotificationPanel />}
    </div>
  );
}
