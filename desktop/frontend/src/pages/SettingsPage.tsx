import { useEffect, useState, type FormEvent } from "react";
import { Archive, ArrowRight, Bell, Cpu, Database, Info, Lock, Monitor, Moon, Palette, ShieldCheck, Sun, User } from "lucide-react";
import { Link } from "react-router-dom";
import { Card, EmptyState, ErrorMessage, PageHeader, Spinner } from "../components/ui";
import { useApp } from "../context/AppContext";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { describeActivity, formatBytes, formatDateTime } from "../services/format";
import type { Theme } from "../services/types";

const ACCENTS = ["#4f6bed", "#7c5cff", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444", "#ec4899", "#64748b"];
const THEMES: { value: Theme; label: string; icon: typeof Sun }[] = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
];

function ProfileSection() {
  const { profile, saveProfile } = useApp();
  const [name, setName] = useState(profile?.display_name ?? "");
  const [status, setStatus] = useState<{ kind: "idle" | "saving" | "saved" } | { kind: "error"; message: string }>({ kind: "idle" });

  useEffect(() => setName(profile?.display_name ?? ""), [profile]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setStatus({ kind: "saving" });
    try {
      await saveProfile(name);
      setStatus({ kind: "saved" });
    } catch (err) {
      setStatus({ kind: "error", message: err instanceof Error ? err.message : String(err) });
    }
  };

  const unchanged = name.trim() === (profile?.display_name ?? "");
  return (
    <Card title="Profile" icon={<User size={16} aria-hidden />}>
      <form className="form-row" onSubmit={submit}>
        <label htmlFor="settings-name">Name</label>
        <input id="settings-name" value={name} maxLength={80} onChange={(e) => { setName(e.target.value); setStatus({ kind: "idle" }); }} />
        <button className="btn btn-primary" type="submit" disabled={!name.trim() || unchanged || status.kind === "saving"}>
          {status.kind === "saving" ? "Saving…" : "Save"}
        </button>
        {status.kind === "saved" && <span className="text-ok small">Saved</span>}
      </form>
      {status.kind === "error" && <ErrorMessage message={status.message} />}
      <p className="muted small">
        More personal details (education, work, skills, preferences) live in the Memory Centre.
      </p>
    </Card>
  );
}

function AppearanceSection() {
  const { settings, updateSettings } = useApp();
  const [error, setError] = useState<string | null>(null);
  const apply = (patch: Parameters<typeof updateSettings>[0]) =>
    updateSettings(patch).then(() => setError(null)).catch((e: Error) => setError(e.message));

  return (
    <Card title="Appearance" icon={<Palette size={16} aria-hidden />}>
      <div className="setting">
        <span className="setting-label">Theme</span>
        <div className="segmented" role="radiogroup" aria-label="Theme">
          {THEMES.map(({ value, label, icon: Icon }) => (
            <button key={value} role="radio" aria-checked={settings.theme === value}
              className={settings.theme === value ? "selected" : ""} onClick={() => apply({ theme: value })}>
              <Icon size={14} aria-hidden /> {label}
            </button>
          ))}
        </div>
      </div>
      <div className="setting">
        <span className="setting-label">Accent colour</span>
        <div className="swatches" role="radiogroup" aria-label="Accent colour">
          {ACCENTS.map((c) => (
            <button key={c} role="radio" aria-checked={settings.accent_color.toLowerCase() === c}
              aria-label={c} className={`swatch${settings.accent_color.toLowerCase() === c ? " selected" : ""}`}
              style={{ background: c }} onClick={() => apply({ accent_color: c })} />
          ))}
          <label className="swatch-custom" title="Custom colour">
            <input type="color" value={settings.accent_color}
              onChange={(e) => apply({ accent_color: e.target.value })} aria-label="Custom accent colour" />
          </label>
        </div>
      </div>
      {error && <ErrorMessage message={error} />}
    </Card>
  );
}

function TasksSection() {
  const { settings, updateSettings } = useApp();
  const [error, setError] = useState<string | null>(null);
  const [time, setTime] = useState(settings.default_reminder_time);
  useEffect(() => setTime(settings.default_reminder_time), [settings.default_reminder_time]);
  const apply = (patch: Parameters<typeof updateSettings>[0]) =>
    updateSettings(patch).then(() => setError(null)).catch((e: Error) => setError(e.message));
  return (
    <Card title="Tasks & reminders" icon={<Bell size={16} aria-hidden />}>
      <label className="setting check">
        <input type="checkbox" checked={settings.notifications_enabled} data-setting="notifications"
          onChange={(e) => apply({ notifications_enabled: e.target.checked })} />
        <span>Show desktop notifications when a reminder goes off
          <span className="muted small"> (reminders still appear on the Tasks page when off)</span></span>
      </label>
      <div className="setting">
        <span className="setting-label">Default reminder time</span>
        <input className="input" type="time" value={time} onChange={(e) => setTime(e.target.value)}
          onBlur={() => time && time !== settings.default_reminder_time && apply({ default_reminder_time: time })}
          aria-label="Default reminder time" />
        <span className="muted small">Used when you ask for a reminder on a day without saying when.</span>
      </div>
      <div className="setting">
        <span className="setting-label">Dates like 3/4 mean</span>
        <div className="segmented" role="radiogroup" aria-label="Date order">
          {([["dmy", "3 April (day first)"], ["mdy", "March 4 (month first)"]] as const).map(([v, label]) => (
            <button key={v} role="radio" aria-checked={settings.date_order === v}
              className={settings.date_order === v ? "selected" : ""} onClick={() => apply({ date_order: v })}>{label}</button>
          ))}
        </div>
      </div>
      {error && <ErrorMessage message={error} />}
    </Card>
  );
}

const PERMS = [
  { key: "perm_read", label: "Read files", hint: "Inside approved folders", options: [["auto", "Automatic"], ["ask", "Ask"], ["off", "Off"]] },
  { key: "perm_write", label: "Create and change files", hint: "Inside read-and-write folders; replacing, moving to the Trash and everything outside always asks",
    options: [["auto", "Automatic"], ["ask", "Ask"], ["off", "Off"]] },
  { key: "perm_execute", label: "Run code and commands", hint: "Always in the sandbox; anything that can change files asks",
    options: [["auto", "Automatic"], ["ask", "Ask"], ["off", "Off"]] },
  { key: "perm_control", label: "Control apps and the screen", hint: "Trusted apps run automatically; sending, deleting, buying and installing always ask",
    options: [["trust", "Trusted apps"], ["ask", "Always ask"], ["off", "Off"]] },
  { key: "perm_transmit", label: "Send anything off this Mac", hint: "Email, websites, network commands",
    options: [["ask", "Always ask"], ["off", "Never"]] },
] as const;

function PermissionsSection() {
  const { settings, updateSettings } = useApp();
  const [error, setError] = useState<string | null>(null);
  const [models, setModels] = useState<string[]>([]);
  useEffect(() => {
    api.models().then((m) => setModels(m.installed.filter((x) => x.capabilities.includes("completion")).map((x) => x.name)))
      .catch(() => setModels([]));
  }, []);
  const apply = (patch: Parameters<typeof updateSettings>[0]) =>
    updateSettings(patch).then(() => setError(null)).catch((e: Error) => setError(e.message));
  return (
    <Card title="Agent permissions" icon={<ShieldCheck size={16} aria-hidden />}>
      <p className="muted small">These levels can only make the agent more careful. Secret folders, the app's own data,
        system changes and terminals stay off-limits whatever you choose.</p>
      {PERMS.map((p) => (
        <div className="setting" key={p.key}>
          <span className="setting-label">{p.label}</span>
          <div className="segmented" role="radiogroup" aria-label={p.label} data-perm={p.key}>
            {p.options.map(([v, label]) => (
              <button key={v} role="radio" aria-checked={settings[p.key] === v}
                className={settings[p.key] === v ? "selected" : ""}
                onClick={() => apply({ [p.key]: v } as Parameters<typeof updateSettings>[0])}>{label}</button>
            ))}
          </div>
          <span className="muted small">{p.hint}</span>
        </div>
      ))}
      <div className="setting">
        <span className="setting-label">Agent model</span>
        <select className="input" value={settings.agent_model ?? ""} aria-label="Agent model"
          onChange={(e) => apply({ agent_model: e.target.value || null })}>
          <option value="">Same as chat</option>
          {settings.agent_model && !models.includes(settings.agent_model) &&
            <option value={settings.agent_model}>{settings.agent_model} (not installed)</option>}
          {models.map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
        <span className="muted small">Used for agent plans and the Developer Centre. A coding model plans more reliably.</span>
      </div>
      <label className="setting check">
        <input type="checkbox" checked={settings.agent_save_memory}
          onChange={(e) => apply({ agent_save_memory: e.target.checked })} />
        <span>Offer a record of each finished task to Memory <span className="muted small">(saved as unconfirmed)</span></span>
      </label>
      {error && <ErrorMessage message={error} />}
    </Card>
  );
}

function AIModelsSection() {
  const { settings } = useApp();
  const models = useApi(() => api.models());
  const d = models.data;
  return (
    <Card title="AI models" icon={<Cpu size={16} aria-hidden />}
      action={<Link to="/settings/models" className="btn btn-sm">Manage <ArrowRight size={14} aria-hidden /></Link>}>
      {models.error && <ErrorMessage message={models.error} onRetry={models.reload} />}
      {d && (
        <dl className="facts">
          <dt>Engine</dt><dd>{d.runtime.reachable ? `Ollama ${d.runtime.version} · running` : "Ollama · not running"}</dd>
          <dt>Installed</dt><dd>{d.installed.length} model{d.installed.length === 1 ? "" : "s"}</dd>
          <dt>Default model</dt><dd>{settings.chat_model ?? "First installed model"}</dd>
        </dl>
      )}
    </Card>
  );
}

function PrivacySection() {
  const { settings } = useApp();
  return (
    <Card title="Privacy" icon={<Lock size={16} aria-hidden />}>
      <dl className="facts">
        <dt>AI processing</dt><dd>Local only, through Ollama on this Mac. Ollama cloud models are disabled and refused.</dd>
        <dt>Network exposure</dt><dd>Backend listens on 127.0.0.1 only and requires a per-launch token.</dd>
        <dt>Memory</dt><dd>Stored only in the local database. Review, edit, export or delete it in the Memory Centre.</dd>
        <dt>Internet research</dt>
        <dd>{settings.internet_research_enabled ? "Enabled" : "Off"} · the module and its switch arrive in Phase 7.</dd>
      </dl>
    </Card>
  );
}

function DataSection() {
  const health = useApi(() => api.databaseHealth());
  const backups = useApi(() => api.listBackups());
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const createBackup = async () => {
    setCreating(true);
    setError(null);
    try {
      await api.createBackup();
      backups.reload();
      health.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setCreating(false);
    }
  };

  return (
    <Card title="Data & storage" icon={<Database size={16} aria-hidden />}
      action={<button className="btn btn-sm" onClick={createBackup} disabled={creating}>
        <Archive size={14} aria-hidden /> {creating ? "Backing up…" : "Back up now"}
      </button>}>
      {health.error && <ErrorMessage message={health.error} onRetry={health.reload} />}
      {health.data && (
        <dl className="facts">
          <dt>Database</dt><dd className="mono">{health.data.path}</dd>
          <dt>Size</dt><dd>{formatBytes(health.data.size_bytes)}</dd>
          <dt>Schema version</dt><dd>{health.data.schema_version}</dd>
          <dt>Integrity</dt><dd className={health.data.ok ? "text-ok" : "text-error"}>{health.data.integrity}</dd>
        </dl>
      )}
      {error && <ErrorMessage message={error} />}
      <h3 className="subheading">Backups</h3>
      {backups.loading && !backups.data && <Spinner />}
      {backups.data && backups.data.length === 0 && <EmptyState>No backups yet.</EmptyState>}
      {backups.data && backups.data.length > 0 && (
        <ul className="list">
          {backups.data.slice(0, 10).map((b) => (
            <li key={b.filename}>
              <span className="mono small">{b.filename}</span>
              <span className="muted">{formatBytes(b.size_bytes)} · {formatDateTime(b.created_at)}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function ActivitySection() {
  const { data, error, reload } = useApi(() => api.activity(30));
  return (
    <Card title="Activity log" icon={<Info size={16} aria-hidden />}>
      {error && <ErrorMessage message={error} onRetry={reload} />}
      {data && data.length === 0 && <EmptyState>No activity recorded.</EmptyState>}
      {data && data.length > 0 && (
        <ul className="list">
          {data.map((a) => (
            <li key={a.id}>
              <span className={a.level === "error" ? "text-error" : ""}>{describeActivity(a.category, a.action)}</span>
              <span className="muted">{formatDateTime(a.timestamp)}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function AboutSection() {
  const { data } = useApi(() => api.health());
  const versions = window.personalAI?.versions ?? {};
  return (
    <Card title="About" icon={<Info size={16} aria-hidden />}>
      <dl className="facts">
        <dt>Version</dt><dd>{data?.version ?? "…"} · Phase 6 (agents)</dd>
        <dt>Electron</dt><dd>{versions.electron ?? "—"}</dd>
        <dt>Chromium</dt><dd>{versions.chrome ?? "—"}</dd>
      </dl>
      <p className="muted small">Shortcuts: ⌘1–⌘9 switch sections · ⌘, opens Settings · ⌘N new chat (in AI Chat).</p>
    </Card>
  );
}

export function SettingsPage() {
  return (
    <div className="page" data-page="settings">
      <PageHeader title="Settings" subtitle="Profile, appearance, data and privacy." />
      <div className="stack">
        <ProfileSection />
        <AppearanceSection />
        <TasksSection />
        <PermissionsSection />
        <AIModelsSection />
        <PrivacySection />
        <DataSection />
        <ActivitySection />
        <AboutSection />
      </div>
    </div>
  );
}
