import { useAuth } from "../../auth";
import { Panel } from "../../components/ui";
import { SettingsForm } from "./SettingsForm";

export default function AppSettings() {
  const { refresh } = useAuth();
  return (
    <div>
      <h1>Application Settings</h1>
      <p className="small muted">General settings. Integration-specific settings (SDRTrunk, Whisper, MCP) are under Integrations and MCP Server; storage, retention and backups under Storage &amp; Backups.</p>
      <div className="grid2">
        <Panel title="Identity and display">
          <SettingsForm onSaved={refresh} fields={[
            { key: "app.display_name", label: "Application name", help: "Shown in the browser title, sign-in page, navigation and when installing the app. Installed apps may need reinstalling to pick up a new name." },
            { key: "app.default_theme", label: "Default theme", type: "select", options: [["system", "Match system"], ["light", "Light"], ["dark", "Dark"]], help: "Users can choose their own theme." },
            { key: "app.timezone", label: "Report time zone", placeholder: "America/Chicago", help: "IANA time zone used for timestamps in PDF/Excel exports. The web interface shows each viewer's local time." },
          ]} />
        </Panel>
        <Panel title="Password policy">
          <SettingsForm fields={[
            { key: "password.min_length", label: "Minimum length", type: "number" },
            { key: "password.require_mixed_case", label: "Require upper and lower case", type: "bool" },
            { key: "password.require_digit", label: "Require a digit", type: "bool" },
            { key: "password.require_symbol", label: "Require a symbol", type: "bool" },
          ]} />
        </Panel>
        <Panel title="Notifications">
          <p className="small muted">Two-tone page notifications go to administrators (per tone pair). Talkgroup activity notifications go to users permitted on that talkgroup — enable them per talkgroup under Systems &amp; Talkgroups.</p>
          <SettingsForm fields={[
            { key: "notifications.talkgroup_cooldown_seconds", label: "Minimum seconds between activity notifications per talkgroup", type: "number" },
            { key: "push.subject", label: "Web Push contact (mailto: or https: URL)", help: "Required by push services to identify the sender." },
          ]} />
        </Panel>
        <Panel title="Sessions">
          <p className="small">Sessions do not expire automatically. To sign people out, use <b>Users → Revoke all sessions</b>, revoke an individual session, or disable the account. Revocation takes effect immediately, including on open apps.</p>
        </Panel>
      </div>
    </div>
  );
}
