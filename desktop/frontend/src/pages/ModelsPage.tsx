import { ArrowLeft, Cpu, Download, HardDrive, SlidersHorizontal, Trash2, X } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { Card, EmptyState, ErrorMessage, PageHeader, Spinner, StatusDot } from "../components/ui";
import { useApp } from "../context/AppContext";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { formatBytes } from "../services/format";
import type { CatalogEntry, Fit, PullJob } from "../services/types";

const FIT_LABEL: Record<Fit, string> = { good: "Good fit", heavy: "Slow on this Mac", too_large: "Too large" };
const ROLE_LABEL: Record<CatalogEntry["role"], string> = {
  chat: "Chat", vision: "Chat + images", coding: "Coding", embedding: "Embeddings",
};

const CAPABILITY: Record<string, string> = {
  completion: "chat", vision: "images", tools: "tools", thinking: "reasoning", embedding: "embeddings",
};

function FitBadge({ fit }: { fit: Fit }) {
  return <span className={`badge fit-${fit}`}>{FIT_LABEL[fit]}</span>;
}

function useErrorState() {
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  return { error, run };
}

function RuntimeCard() {
  const { settings, updateSettings } = useApp();
  const runtime = useApi(() => api.runtime(), [], 5_000);
  const { error, run } = useErrorState();
  const [starting, setStarting] = useState(false);
  const r = runtime.data;
  return (
    <Card title="Local AI engine (Ollama)" icon={<Cpu size={16} aria-hidden />}>
      {runtime.error && <ErrorMessage message={runtime.error} onRetry={runtime.reload} />}
      {!r && !runtime.error && <Spinner />}
      {r && (
        <>
          <div className="status-badges">
            <StatusDot ok={r.reachable} label={r.reachable ? `Running · version ${r.version}` : "Not running"} />
            <StatusDot ok={r.installed} label={r.installed ? "Installed" : "Not installed"} />
          </div>
          <dl className="facts top-gap">
            <dt>Address</dt><dd className="mono">{r.url} (this Mac only)</dd>
            {r.binary && <><dt>Program</dt><dd className="mono">{r.binary}</dd></>}
            <dt>Cloud models</dt><dd>Disabled. Only local models are used.</dd>
          </dl>
          {!r.installed && (
            <p className="muted small">Install it with <code>scripts/install-ollama.sh</code> in the project folder, then restart the app.</p>
          )}
          <div className="row-actions">
            {r.installed && !r.reachable && (
              <button className="btn btn-primary btn-sm" disabled={starting} onClick={() => {
                setStarting(true);
                run(async () => { await api.startRuntime(); runtime.reload(); }).finally(() => setStarting(false));
              }}>{starting ? "Starting…" : "Start Ollama"}</button>
            )}
            <label className="check">
              <input type="checkbox" checked={settings.ollama_autostart}
                onChange={(e) => run(() => updateSettings({ ollama_autostart: e.target.checked }))} />
              Start Ollama automatically with the app
            </label>
          </div>
          {error && <ErrorMessage message={error} />}
        </>
      )}
    </Card>
  );
}

function PullProgress({ job, onChange }: { job: PullJob; onChange: () => void }) {
  const pct = job.total ? Math.round((job.completed / job.total) * 100) : 0;
  return (
    <div className="pull">
      <div className="meter-row">
        <span className="mono">{job.model}</span>
        <span className="muted">
          {job.state === "running" && (job.total ? `${pct}% · ${formatBytes(job.completed)} of ${formatBytes(job.total)}` : job.status)}
          {job.state === "done" && "Downloaded"}
          {job.state === "cancelled" && "Cancelled"}
          {job.state === "failed" && <span className="text-error">Failed: {job.error}</span>}
        </span>
      </div>
      {job.state === "running" && (
        <div className="meter-track"><div className="meter-fill" style={{ width: `${pct}%` }} /></div>
      )}
      <button className="icon-btn" aria-label={job.state === "running" ? `Cancel ${job.model}` : `Dismiss ${job.model}`}
        title={job.state === "running" ? "Cancel download" : "Dismiss"}
        onClick={() => api.cancelPull(job.model).then(onChange)}>
        <X size={14} aria-hidden />
      </button>
    </div>
  );
}

function ModelsSection() {
  const { settings, updateSettings } = useApp();
  const pulls = useApi(() => api.pulls(), [], 1_000);
  const running = (pulls.data ?? []).some((j) => j.state === "running");
  const models = useApi(() => api.models(), [], running ? 3_000 : 15_000);
  const catalog = useApi(() => api.catalog(), [], 30_000);
  const { error, run } = useErrorState();
  const [custom, setCustom] = useState("");

  // Refresh lists when a download finishes.
  const doneCount = (pulls.data ?? []).filter((j) => j.state === "done").length;
  useEffect(() => {
    models.reload();
    catalog.reload();
  }, [doneCount]); // eslint-disable-line react-hooks/exhaustive-deps

  const pull = (name: string) => run(async () => { await api.pullModel(name); pulls.reload(); });
  const pulling = new Set((pulls.data ?? []).filter((j) => j.state === "running").map((j) => j.model));
  const reachable = models.data?.runtime.reachable ?? false;

  const remove = (name: string, size: number) => {
    if (!window.confirm(`Permanently delete ${name}? This frees ${formatBytes(size)}. You can download it again later.`)) return;
    run(async () => { await api.deleteModel(name); models.reload(); catalog.reload(); });
  };

  const submitCustom = (e: FormEvent) => {
    e.preventDefault();
    if (custom.trim()) pull(custom.trim()).then(() => setCustom(""));
  };

  return (
    <>
      <Card title="Installed models" icon={<HardDrive size={16} aria-hidden />}>
        {models.error && <ErrorMessage message={models.error} onRetry={models.reload} />}
        {!models.data && !models.error && <Spinner />}
        {models.data && !reachable && <EmptyState>Start Ollama to see installed models.</EmptyState>}
        {models.data && reachable && models.data.installed.length === 0 && (
          <EmptyState>No models yet. Download one from the recommendations below.</EmptyState>
        )}
        {models.data && models.data.installed.length > 0 && (
          <table className="table">
            <thead>
              <tr><th>Default</th><th>Model</th><th>Size</th><th>Memory</th><th>Abilities</th><th aria-label="Actions" /></tr>
            </thead>
            <tbody>
              {models.data.installed.map((m) => {
                const chat = m.capabilities.includes("completion");
                return (
                  <tr key={m.name}>
                    <td>
                      {chat && (
                        <input type="radio" name="default-model" aria-label={`Use ${m.name} by default`}
                          checked={settings.chat_model === m.name ||
                            (!settings.chat_model && m.name === models.data!.installed.find((x) => x.capabilities.includes("completion"))?.name)}
                          onChange={() => run(() => updateSettings({ chat_model: m.name }))} />
                      )}
                    </td>
                    <td>
                      <div className="mono">{m.name}</div>
                      <div className="muted small">{[m.parameter_size, m.quantization].filter(Boolean).join(" · ")}</div>
                    </td>
                    <td>{formatBytes(m.size_bytes)}</td>
                    <td>
                      <div>≈{m.est_ram_gb} GB <FitBadge fit={m.fit} /></div>
                      {m.loaded && <div className="small text-ok">Loaded now{m.loaded_bytes ? ` · ${formatBytes(m.loaded_bytes)}` : ""}</div>}
                    </td>
                    <td className="small">{m.capabilities.map((c) => CAPABILITY[c] ?? c).join(", ")}</td>
                    <td className="row-actions-cell">
                      {m.loaded && (
                        <button className="btn btn-sm" onClick={() => run(async () => { await api.unloadModel(m.name); models.reload(); })}>
                          Unload
                        </button>
                      )}
                      <button className="icon-btn danger" title={`Delete ${m.name}`} aria-label={`Delete ${m.name}`}
                        onClick={() => remove(m.name, m.size_bytes)}>
                        <Trash2 size={15} aria-hidden />
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {(pulls.data ?? []).length > 0 && (
          <>
            <h3 className="subheading">Downloads</h3>
            {pulls.data!.map((j) => <PullProgress key={j.model} job={j} onChange={pulls.reload} />)}
          </>
        )}
        {error && <ErrorMessage message={error} />}
      </Card>

      <Card title="Recommended for this Mac" icon={<Download size={16} aria-hidden />}>
        {catalog.data && (
          <p className="muted small">
            Based on {formatBytes(catalog.data.total_ram_bytes)} of memory and CPU-only processing.
            Memory figures are estimates at a 4K context.
          </p>
        )}
        {catalog.error && <ErrorMessage message={catalog.error} onRetry={catalog.reload} />}
        {catalog.data && (
          <ul className="catalog">
            {catalog.data.models.map((m) => (
              <li key={m.name}>
                <div className="catalog-main">
                  <span className="mono">{m.name}</span>
                  {m.recommended && <span className="badge accent">Recommended</span>}
                  <span className="badge">{ROLE_LABEL[m.role]}</span>
                  <FitBadge fit={m.fit} />
                </div>
                <div className="muted small">{m.summary} · {m.download_gb} GB download · ≈{m.est_ram_gb} GB memory</div>
                <div className="catalog-action">
                  {m.installed ? <span className="small text-ok">Installed</span> : (
                    <button className="btn btn-sm" disabled={!reachable || pulling.has(m.name) || m.fit === "too_large"}
                      onClick={() => pull(m.name)}>
                      {pulling.has(m.name) ? "Downloading…" : "Download"}
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
        <form className="form-row top-gap" onSubmit={submitCustom}>
          <label htmlFor="custom-model" className="wide-label">Other model</label>
          <input id="custom-model" value={custom} onChange={(e) => setCustom(e.target.value)}
            placeholder="Any model name from ollama.com/library, e.g. mistral:7b" />
          <button className="btn btn-sm" type="submit" disabled={!reachable || !custom.trim()}>Download</button>
        </form>
      </Card>
    </>
  );
}

const CONTEXT_OPTIONS = [2048, 4096, 8192, 16384, 32768];

function GenerationSection() {
  const { settings, updateSettings } = useApp();
  const [temperature, setTemperature] = useState(settings.temperature);
  const [instructions, setInstructions] = useState(settings.custom_instructions);
  const [saved, setSaved] = useState(false);
  const { error, run } = useErrorState();

  return (
    <Card title="Response settings" icon={<SlidersHorizontal size={16} aria-hidden />}>
      <div className="setting">
        <label className="setting-label" htmlFor="temperature">Creativity</label>
        <input id="temperature" type="range" min={0} max={1.5} step={0.1} value={temperature}
          onChange={(e) => setTemperature(Number(e.target.value))}
          onPointerUp={() => run(() => updateSettings({ temperature }))}
          onKeyUp={() => run(() => updateSettings({ temperature }))} />
        <span className="muted small">{temperature.toFixed(1)} · {temperature < 0.4 ? "precise" : temperature < 0.9 ? "balanced" : "creative"}</span>
      </div>
      <div className="setting">
        <label className="setting-label" htmlFor="ctx">Context length</label>
        <select id="ctx" value={settings.context_length}
          onChange={(e) => run(() => updateSettings({ context_length: Number(e.target.value) }))}>
          {CONTEXT_OPTIONS.map((n) => <option key={n} value={n}>{n.toLocaleString()} tokens</option>)}
        </select>
        <span className="muted small">Longer remembers more of the chat but uses more memory and is slower.</span>
      </div>
      <div className="setting">
        <label className="setting-label" htmlFor="keepalive">Keep model loaded</label>
        <select id="keepalive" value={settings.keep_alive_minutes}
          onChange={(e) => run(() => updateSettings({ keep_alive_minutes: Number(e.target.value) }))}>
          {[0, 5, 10, 30, 60].map((n) => <option key={n} value={n}>{n === 0 ? "Unload right away" : `${n} minutes`}</option>)}
        </select>
        <span className="muted small">After the last message. Keeping it loaded makes the next reply start faster.</span>
      </div>
      <div className="setting">
        <span className="setting-label">Reasoning</span>
        <label className="check">
          <input type="checkbox" checked={settings.thinking_enabled}
            onChange={(e) => run(() => updateSettings({ thinking_enabled: e.target.checked }))} />
          Let reasoning models think before answering (slower; only some models support it)
        </label>
      </div>
      <form onSubmit={(e) => { e.preventDefault(); run(async () => { await updateSettings({ custom_instructions: instructions }); setSaved(true); }); }}>
        <label className="setting-label block" htmlFor="instructions">Custom instructions</label>
        <textarea id="instructions" className="textarea" rows={4} maxLength={2000} value={instructions}
          onChange={(e) => { setInstructions(e.target.value); setSaved(false); }}
          placeholder="How should the assistant respond? e.g. “Use British English. Keep answers short unless I ask for detail.”" />
        <div className="row-actions">
          <button className="btn btn-primary btn-sm" type="submit" disabled={instructions === settings.custom_instructions}>Save instructions</button>
          {saved && <span className="small text-ok">Saved</span>}
          <span className="muted small push-right">{instructions.length}/2000</span>
        </div>
      </form>
      {error && <ErrorMessage message={error} />}
    </Card>
  );
}

export function ModelsPage() {
  return (
    <div className="page" data-page="models">
      <Link to="/settings" className="back-link"><ArrowLeft size={14} aria-hidden /> Settings</Link>
      <PageHeader title="AI models" subtitle="Local models, downloads and how responses are generated." />
      <div className="stack wide">
        <RuntimeCard />
        <ModelsSection />
        <GenerationSection />
      </div>
    </div>
  );
}
