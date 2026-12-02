import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useNavigate } from "react-router-dom";
import { post } from "./api";
import { useAuth } from "./auth";
import { live } from "./live";
import Login from "./pages/Login";
import Scanner from "./pages/Scanner";
import Recall from "./pages/Recall";
import Account from "./pages/Account";
import Admin from "./pages/admin/Admin";
import { useToast } from "./components/ui";

function useLiveNotifications() {
  const toast = useToast();
  useEffect(() => {
    return live.on((msg) => {
      if (msg.type !== "notification") return;
      const n = msg.data;
      toast(`${n.title}: ${n.body}`);
      if (document.visibilityState !== "visible" && "Notification" in window && Notification.permission === "granted") {
        navigator.serviceWorker?.ready.then((r) => r.showNotification(n.title, { body: n.body, tag: `n-${n.id}`, icon: "/icons/icon-192.png" })).catch(() => {});
      }
    });
  }, [toast]);
}

function OfflineBanner() {
  const [online, setOnline] = useState(navigator.onLine);
  useEffect(() => {
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    return () => { window.removeEventListener("online", on); window.removeEventListener("offline", off); };
  }, []);
  if (online) return null;
  return <div className="alert err" style={{ margin: 0, borderRadius: 0 }}>You are offline. Live audio and updates will resume automatically when the connection returns.</div>;
}

export default function App() {
  const { me, loading, appName, setMe } = useAuth();
  const nav = useNavigate();

  useEffect(() => {
    if (me) { live.start(); return () => live.stop(); }
  }, [me]);
  useLiveNotifications();

  if (loading) return null;
  if (!me) return <Login />;
  const u = me.user;
  if (u.must_change_password) return <><TopBar minimal /><Account forced /></>;

  if (u.kind === "device") {
    return (
      <div className="shell">
        <OfflineBanner />
        <div className="topbar"><span className="brand">{appName}</span><span className="spacer" /><span className="small">{u.username}</span></div>
        <div className="main flush"><Scanner device /></div>
      </div>
    );
  }

  const home = u.can_scanner ? "/scanner" : u.can_recall ? "/recall" : u.is_admin ? "/admin" : "/account";

  async function signOut() {
    try { await post("/api/auth/logout"); } catch { /* ignore */ }
    setMe(null);
    nav("/");
  }

  return (
    <div className="shell">
      <TopBar onSignOut={signOut} />
      <OfflineBanner />
      <div className="main flush">
        <Routes>
          {u.can_scanner && <Route path="/scanner" element={<Scanner />} />}
          {u.can_recall && <Route path="/recall" element={<Recall />} />}
          {u.is_admin && <Route path="/admin/*" element={<Admin />} />}
          <Route path="/account" element={<Account />} />
          <Route path="*" element={<Navigate to={home} replace />} />
        </Routes>
      </div>
    </div>
  );
}

function TopBar({ minimal, onSignOut }: { minimal?: boolean; onSignOut?: () => void }) {
  const { me, appName } = useAuth();
  const u = me!.user;
  return (
    <div className="topbar">
      <span className="brand">{appName}</span>
      {!minimal && (
        <nav>
          {u.can_scanner && <NavLink to="/scanner">Scanner</NavLink>}
          {u.can_recall && <NavLink to="/recall">Recall</NavLink>}
          {u.is_admin && <NavLink to="/admin">Administration</NavLink>}
        </nav>
      )}
      <span className="spacer" />
      <div className="user">
        {!minimal && <NavLink to="/account" style={{ color: "inherit" }}>{u.username}</NavLink>}
        {onSignOut && <button className="btn small" onClick={onSignOut}>Sign out</button>}
      </div>
    </div>
  );
}
