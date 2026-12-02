import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { get } from "./api";
import type { User } from "./types";

interface Me { user: User; app_name: string; version: string; vapid_public_key: string }
interface AuthState { me: Me | null; loading: boolean; appName: string; refresh: () => Promise<void>; setMe: (m: Me | null) => void }

const Ctx = createContext<AuthState>({ me: null, loading: true, appName: "Open-P25", refresh: async () => {}, setMe: () => {} });
export const useAuth = () => useContext(Ctx);

export function applyTheme(theme: string) {
  const dark = theme === "dark" || (theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  localStorage.setItem("op25-theme", theme);
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [appName, setAppName] = useState("Open-P25");

  const refresh = useCallback(async () => {
    try {
      const m = await get<Me>("/api/auth/me");
      setMe(m);
      setAppName(m.app_name);
      applyTheme(m.user.theme);
    } catch {
      setMe(null);
      try {
        const info = await get("/api/public/info");
        setAppName(info.app_name);
      } catch { /* offline */ }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => { document.title = appName; }, [appName]);
  useEffect(() => {
    const h = () => setMe(null);
    window.addEventListener("op25:unauthorized", h);
    return () => window.removeEventListener("op25:unauthorized", h);
  }, []);

  return <Ctx.Provider value={{ me, loading, appName, refresh, setMe }}>{children}</Ctx.Provider>;
}
