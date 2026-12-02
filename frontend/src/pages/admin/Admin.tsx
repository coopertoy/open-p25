import { NavLink, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import Dashboard from "./Dashboard";
import Users from "./Users";
import Profiles from "./Profiles";
import Directory from "./Directory";
import Paging from "./Paging";
import Groups from "./Groups";
import Integrations from "./Integrations";
import Mcp from "./Mcp";
import StorageBackups from "./StorageBackups";
import AppSettings from "./AppSettings";
import AuditLog from "./AuditLog";
import Diagnostics from "./Diagnostics";
import Exports from "./Exports";

const NAV: [string, [string, string][]][] = [
  ["Overview", [["dashboard", "Dashboard"], ["diagnostics", "Diagnostics"], ["audit", "Audit Log"]]],
  ["Accounts", [["users", "Users"], ["devices", "Dedicated Devices"], ["profiles", "Scanner Profiles"]]],
  ["Radio", [["directory", "Systems & Talkgroups"], ["paging", "Two-Tone Paging"], ["groups", "Traffic Groups"], ["exports", "Exports"]]],
  ["System", [["integrations", "Integrations"], ["mcp", "MCP Server"], ["storage", "Storage & Backups"], ["settings", "Application Settings"]]],
];

export default function Admin() {
  const loc = useLocation();
  const nav = useNavigate();
  const current = loc.pathname.split("/")[2] || "dashboard";
  return (
    <div className="admin-layout">
      <aside className="sidenav" aria-label="Administration">
        {NAV.map(([group, items]) => (
          <div key={group}>
            <div className="group">{group}</div>
            {items.map(([path, label]) => <NavLink key={path} to={`/admin/${path}`}>{label}</NavLink>)}
          </div>
        ))}
      </aside>
      <div className="mobile-admin-nav">
        <select value={current} onChange={(e) => nav(`/admin/${e.target.value}`)} style={{ width: "100%" }}>
          {NAV.map(([group, items]) => <optgroup key={group} label={group}>{items.map(([p, l]) => <option key={p} value={p}>{l}</option>)}</optgroup>)}
        </select>
      </div>
      <div className="admin-content">
        <Routes>
          <Route path="dashboard" element={<Dashboard />} />
          <Route path="diagnostics" element={<Diagnostics />} />
          <Route path="audit" element={<AuditLog />} />
          <Route path="users" element={<Users kind="user" />} />
          <Route path="devices" element={<Users kind="device" />} />
          <Route path="profiles" element={<Profiles />} />
          <Route path="directory" element={<Directory />} />
          <Route path="paging" element={<Paging />} />
          <Route path="groups" element={<Groups />} />
          <Route path="exports" element={<Exports />} />
          <Route path="integrations" element={<Integrations />} />
          <Route path="mcp" element={<Mcp />} />
          <Route path="storage" element={<StorageBackups />} />
          <Route path="settings" element={<AppSettings />} />
          <Route path="*" element={<Navigate to="dashboard" replace />} />
        </Routes>
      </div>
    </div>
  );
}
