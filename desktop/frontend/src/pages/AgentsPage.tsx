// Agent Centre: give the assistant a multi-step task, watch its plan run,
// approve sensitive steps, and manage which folders and apps it may use.

import {
  Ban, Bot, Check, CircleAlert, CircleCheck, CircleDashed, CircleSlash, CircleX, Clock, FolderOpen, FolderPlus,
  LoaderCircle, Play, ShieldAlert, ShieldCheck, Square, Trash2, X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Card, EmptyState, ErrorMessage, PageHeader, Spinner, StatusDot } from "../components/ui";
import { api } from "../services/api";
import { relativeTime } from "../services/format";
import type {
  AgentRun, AgentRunSummary, AgentStatus, AgentStep, Approval, Risk, RunStatus, StepStatus, TrustedApp, WorkspaceRoot,
} from "../services/types";

const EXAMPLES = [
  "Organise the files in my Workspace into folders by type",
  "Summarise my recent activity into a report called Weekly summary.docx",
  "Prepare today's task list as a Markdown file",
  "Analyse the project in my Workspace and write an overview",
  "Create a spreadsheet of the documents in my Workspace with their sizes",
  "Create a small Python project called hello with a test",
];

const RUN_LABEL: Record<RunStatus, string> = {
  planning: "Planning", running: "Running", awaiting_approval: "Needs your OK", succeeded: "Done",
  partial: "Partly done", failed: "Didn't complete", cancelled: "Cancelled",
};

const STEP_LABEL: Record<StepStatus, string> = {
  pending: "Waiting", awaiting_approval: "Needs your OK", running: "Running", done: "Done", failed: "Failed",
  skipped: "Skipped", denied: "Declined", blocked: "Not allowed",
};

const RISK_LABEL: Record<Risk, string> = {
  routine: "Routine", sensitive: "Asks first", dangerous: "Sensitive", blocked: "Blocked",
};

function StepIcon({ status }: { status: StepStatus }) {
  const p = { size: 16, "aria-hidden": true } as const;
  switch (status) {
    case "done": return <CircleCheck {...p} className="ok" />;
    case "failed": return <CircleX {...p} className="bad" />;
    case "running": return <LoaderCircle {...p} className="spin" />;
    case "awaiting_approval": return <ShieldAlert {...p} className="warn" />;
    case "blocked": return <Ban {...p} className="bad" />;
    case "denied": return <CircleSlash {...p} className="muted" />;
    case "skipped": return <CircleDashed {...p} className="muted" />;
    default: return <Clock {...p} className="muted" />;
  }
}

export function RiskBadge({ risk }: { risk: Risk | null }) {
  if (!risk) return null;
  return <span className={`risk-badge risk-${risk}`}>{RISK_LABEL[risk]}</span>;
}

function argText(v: unknown): string {
  if (typeof v === "string") return v;
  return JSON.stringify(v);
}

function Args({ args }: { args: Record<string, unknown> }) {
  const entries = Object.entries(args);
  if (!entries.length) return null;
  return (
    <dl className="step-args">
      {entries.map(([k, v]) => {
        const t = argText(v);
        return (
          <div key={k}><dt>{k}</dt><dd className={t.length > 200 || t.includes("\n") ? "long" : ""}>{t}</dd></div>
        );
      })}
    </dl>
  );
}

/** One approval card with the exact action, the reason and the three choices. */
export function ApprovalCard({ approval, onDone }: { approval: Approval; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const d = approval.detail;
  const decide = (decision: "approve" | "deny", always = false) => {
    setBusy(true);
    api.decide(approval.id, decision, always).then(onDone).catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };
  const app = d.trust_app;
  return (
    <div className={`approval-card risk-${approval.risk_level}`} data-approval={approval.id}>
      <header>
        <ShieldAlert size={18} aria-hidden />
        <div>
          <strong>Step {d.position}: {d.tool}</strong>
          <p>{approval.reason}</p>
        </div>
        <RiskBadge risk={approval.risk_level} />
      </header>
      {d.why && <p className="muted small">The agent's reason: {d.why}</p>}
      {d.args && <Args args={d.args} />}
      <div className="row-actions">
        <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => decide("approve")} data-action="approve">
          <Check size={14} aria-hidden /> {app ? "Allow once" : "Allow"}
        </button>
        {app && (
          <button className="btn btn-sm" disabled={busy} onClick={() => decide("approve", true)} data-action="always">
            <ShieldCheck size={14} aria-hidden /> Always allow {app.replace(/\b\w/g, (c) => c.toUpperCase())}
          </button>
        )}
        <button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => decide("deny")} data-action="deny">
          <X size={14} aria-hidden /> Deny
        </button>
      </div>
      {error && <ErrorMessage message={error} />}
    </div>
  );
}

function StepRow({ step }: { step: AgentStep }) {
  const [open, setOpen] = useState(step.status === "failed" || step.status === "blocked");
  const text = step.output?.text;
  return (
    <li className={`step step-${step.status}`} data-step={step.position} data-status={step.status}>
      <button className="step-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <StepIcon status={step.status} />
        <span className="step-num">{step.position}</span>
        <span className="step-tool">{step.tool}</span>
        <span className="step-why">{step.why}</span>
        <RiskBadge risk={step.risk} />
        <span className="step-status">{STEP_LABEL[step.status]}</span>
      </button>
      {open && (
        <div className="step-body">
          <Args args={step.args} />
          {step.risk_reason && <p className="muted small">Risk: {step.risk_reason}</p>}
          {step.error && <p className="step-error"><CircleAlert size={14} aria-hidden /> {step.error}</p>}
          {step.verified !== null && (
            <p className={`small ${step.verified ? "ok" : "bad"}`}>
              {step.verified ? "Checked: " : "Check failed: "}{step.verify_note}
            </p>
          )}
          {step.attempts > 1 && <p className="muted small">Tried {step.attempts} times.</p>}
          {text && <pre className="step-output">{text}</pre>}
        </div>
      )}
    </li>
  );
}

function RunDetail({ id, onChange }: { id: number; onChange: () => void }) {
  const [run, setRun] = useState<AgentRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const navigate = useNavigate();
  const load = useCallback(() => api.agentRun(id).then((r) => { setRun(r); setError(null); })
    .catch((e: Error) => setError(e.message)), [id]);
  useEffect(() => { setRun(null); load(); }, [load]);
  const live = run && ["planning", "running"].includes(run.status);
  useEffect(() => {
    if (!run || ["succeeded", "partial", "failed", "cancelled"].includes(run.status)) return;
    const t = setInterval(load, live ? 1000 : 3000);
    return () => clearInterval(t);
  }, [run, live, load]);
  const prev = run?.status;
  useEffect(() => { if (prev) onChange(); }, [prev, onChange]);

  if (error) return <ErrorMessage message={error} onRetry={load} />;
  if (!run) return <Spinner />;
  const pending = run.approvals.filter((a) => a.status === "pending");
  const changed = run.result?.changed ?? [];
  const finished = ["succeeded", "partial", "failed", "cancelled"].includes(run.status);
  return (
    <div className="run-detail" data-run={run.id} data-status={run.status}>
      <header className="run-head">
        <div>
          <h2>{run.goal || run.instruction}</h2>
          {run.goal && <p className="muted">“{run.instruction}”</p>}
          <p className="muted small">
            {run.model && <>Model {run.model} · </>}{relativeTime(run.created_at)}
            {run.rounds > 1 && <> · {run.rounds} planning rounds</>}
          </p>
        </div>
        <span className={`run-status status-${run.status}`}>
          {live && <LoaderCircle size={14} className="spin" aria-hidden />} {RUN_LABEL[run.status]}
        </span>
      </header>
      {run.status === "planning" && !run.steps.length && <Spinner label="Making a plan with the local model…" />}
      {pending.map((a) => <ApprovalCard key={a.id} approval={a} onDone={load} />)}
      {run.steps.length > 0 && <ol className="steps">{run.steps.map((s) => <StepRow key={s.id} step={s} />)}</ol>}
      {finished && (
        <section className={`run-summary status-${run.status}`} data-summary>
          <h3>Report</h3>
          <p>{run.summary}</p>
          {changed.length > 0 && (
            <ul className="changed-files">
              {changed.map((c, i) => (
                <li key={i}>
                  <span className="muted small">{c.action}</span> <code>{c.path}</code>
                  {c.action !== "trashed" && (
                    <button className="btn btn-ghost btn-sm" onClick={() => api.reveal(c.path).catch(() => undefined)}>
                      <FolderOpen size={13} aria-hidden /> Show in Finder
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {run.memory_id && (
            <p className="muted small">Saved to <button className="link" onClick={() => navigate("/memory")}>Memory</button> as
              unconfirmed — confirm it there if you want the assistant to remember this.</p>
          )}
        </section>
      )}
      <div className="row-actions">
        {!finished && (
          <button className="btn btn-sm" onClick={() => api.cancelAgent(run.id).then(load)} data-action="cancel">
            <Square size={13} aria-hidden /> Cancel
          </button>
        )}
        {finished && (
          <button className="btn btn-ghost btn-sm" onClick={() => api.deleteAgentRun(run.id).then(() => {
            onChange(); navigate("/agents");
          })}><Trash2 size={13} aria-hidden /> Delete from history</button>
        )}
      </div>
    </div>
  );
}

function FoldersPanel() {
  const [roots, setRoots] = useState<WorkspaceRoot[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [path, setPath] = useState("");
  const load = () => api.roots().then(setRoots).catch((e: Error) => setError(e.message));
  useEffect(() => { load(); }, []);
  const add = async (p: string, access: "read" | "readwrite" = "read") => {
    try {
      await api.addRoot(p, access);
      setPath("");
      setError(null);
      load();
    } catch (e) { setError((e as Error).message); }
  };
  const pick = async () => {
    const p = await window.personalAI?.pickFolder?.();
    if (p) add(p);
  };
  return (
    <Card title="Approved folders" icon={<FolderOpen size={16} aria-hidden />}>
      <p className="muted small">The agent works freely only in these folders. Anything else asks you first; secret
        folders (like ~/.ssh) and the app's own data are always off-limits.</p>
      {!roots ? <Spinner /> : (
        <ul className="roots" data-roots>
          {roots.map((r) => (
            <li key={r.id} data-root={r.path}>
              <div>
                <code title={r.path}>{r.path.replace(/^\/Users\/[^/]+/, "~")}</code>
                {r.builtin && <span className="chip">Workspace</span>}
                {!r.exists && <span className="chip warn">missing</span>}
              </div>
              <div className="row-actions">
                <select className="input input-sm" value={r.access} disabled={r.builtin} aria-label="Access"
                  onChange={(e) => api.updateRoot(r.id, e.target.value as "read" | "readwrite").then(load)
                    .catch((er: Error) => setError(er.message))}>
                  <option value="read">Read only</option>
                  <option value="readwrite">Read and write</option>
                </select>
                {!r.builtin && (
                  <button className="btn btn-ghost btn-sm" aria-label={`Remove ${r.path}`}
                    onClick={() => api.removeRoot(r.id).then(load)}><X size={14} aria-hidden /></button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      <div className="row-actions">
        {window.personalAI?.pickFolder && (
          <button className="btn btn-sm" onClick={pick} data-action="pick-folder">
            <FolderPlus size={14} aria-hidden /> Add folder…
          </button>
        )}
        <form className="inline-form" onSubmit={(e) => { e.preventDefault(); if (path.trim()) add(path.trim()); }}>
          <input className="input input-sm" placeholder="or type a path, e.g. ~/Documents/University" value={path}
            onChange={(e) => setPath(e.target.value)} aria-label="Folder path" />
        </form>
      </div>
      {error && <ErrorMessage message={error} />}
    </Card>
  );
}

function AppsPanel({ status, reload }: { status: AgentStatus | null; reload: () => void }) {
  const [apps, setApps] = useState<TrustedApp[] | null>(null);
  const load = () => api.trustedApps().then(setApps).catch(() => setApps([]));
  useEffect(() => { load(); }, []);
  return (
    <Card title="Apps and screen" icon={<ShieldCheck size={16} aria-hidden />}>
      <div className="facts-row">
        <StatusDot ok={status ? status.accessibility : null}
          label={status?.accessibility ? "Screen control allowed" : "Screen control not allowed yet"} />
        <StatusDot ok={status ? status.sandbox : null} label={status?.sandbox ? "Sandbox ready" : "Sandbox unavailable"} />
      </div>
      {status && !status.accessibility && (
        <p className="muted small">To let the agent read windows, click and type, turn on <b>Accessibility</b> for this
          app in System Settings → Privacy &amp; Security → Accessibility (when developing, it's the terminal or editor
          that started the app). Scripted actions such as Notes and Calendar work without it; macOS asks once per app.
          <button className="link" onClick={() => api.openAccessibility().then(() => setTimeout(reload, 4000))}> Open
            Accessibility settings</button></p>
      )}
      <h3 className="small-heading">Trusted apps</h3>
      {!apps ? <Spinner /> : apps.length === 0 ? (
        <EmptyState>None yet. The first time the agent uses an app you can choose “Always allow”.</EmptyState>
      ) : (
        <ul className="roots">
          {apps.map((a) => (
            <li key={a.app}><span>{a.label || a.app}</span>
              <button className="btn btn-ghost btn-sm" onClick={() => api.untrustApp(a.app).then(load)}>Remove</button></li>
          ))}
        </ul>
      )}
      <p className="muted small">Even trusted apps ask before sending, deleting, buying or installing anything. Terminals,
        password managers and this app itself can't be controlled.</p>
    </Card>
  );
}

export function AgentsPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [runs, setRuns] = useState<AgentRunSummary[] | null>(null);
  const [status, setStatus] = useState<AgentStatus | null>(null);
  const [instruction, setInstruction] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    api.agentRuns().then(setRuns).catch((e: Error) => setError(e.message));
    api.agentStatus().then(setStatus).catch(() => undefined);
  }, []);
  useEffect(() => { load(); }, [load]);
  const active = useMemo(() => runs?.some((r) => !["succeeded", "partial", "failed", "cancelled"].includes(r.status)), [runs]);
  useEffect(() => {
    if (!active) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [active, load]);

  const start = async () => {
    if (instruction.trim().length < 3) return;
    setBusy(true);
    try {
      const run = await api.startAgent(instruction.trim());
      setInstruction("");
      setError(null);
      load();
      navigate(`/agents/${run.id}`);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const selected = id ? Number(id) : null;

  return (
    <div className="page agents-page" data-page="agents">
      <PageHeader title="Agent Centre" subtitle="Give the assistant a task. Routine steps run on their own; anything sensitive waits for you." />
      <div className="agents-layout">
        <div className="agents-main">
          <Card>
            <form onSubmit={(e) => { e.preventDefault(); start(); }} className="agent-form">
              <textarea className="input" rows={3} value={instruction} data-agent-input
                placeholder="What should the assistant do? e.g. “Organise my university documents by subject”"
                onChange={(e) => setInstruction(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) start(); }} />
              <div className="row-actions">
                <button className="btn btn-primary" disabled={busy || instruction.trim().length < 3 || !status?.model}
                  data-action="start-agent">
                  <Play size={14} aria-hidden /> Start task
                </button>
                {status && (
                  <span className="muted small">
                    {status.model ? <>Using {status.model}{!status.using_preferred && status.preferred_model &&
                      <> ({status.preferred_model} isn't installed)</>}</> : status.model_error}
                  </span>
                )}
              </div>
            </form>
            <div className="chips examples">
              {EXAMPLES.map((ex) => (
                <button key={ex} className="chip chip-button" onClick={() => setInstruction(ex)}>{ex}</button>
              ))}
            </div>
            {error && <ErrorMessage message={error} />}
          </Card>
          {selected ? (
            <Card><RunDetail id={selected} onChange={load} /></Card>
          ) : (
            <Card title="How it works" icon={<Bot size={16} aria-hidden />}>
              <ol className="how">
                <li>The local model turns your request into a plan of steps using the available tools.</li>
                <li>Each step is classified: <RiskBadge risk="routine" /> steps run automatically,
                  <RiskBadge risk="sensitive" /> and <RiskBadge risk="dangerous" /> steps wait for your OK,
                  <RiskBadge risk="blocked" /> steps never run.</li>
                <li>Every result is checked. Failures are reported, never hidden.</li>
                <li>A short record is offered to Memory, unconfirmed.</li>
              </ol>
            </Card>
          )}
        </div>
        <aside className="agents-side">
          <Card title="Tasks" icon={<Bot size={16} aria-hidden />}>
            {!runs ? <Spinner /> : runs.length === 0 ? <EmptyState>No tasks yet.</EmptyState> : (
              <ul className="run-list" data-runs>
                {runs.map((r) => (
                  <li key={r.id}>
                    <button className={`run-item ${r.id === selected ? "selected" : ""}`} onClick={() => navigate(`/agents/${r.id}`)}>
                      <span className="run-title">{r.goal || r.instruction}</span>
                      <span className={`run-status status-${r.status}`}>{RUN_LABEL[r.status]}
                        {r.steps > 0 && ` · ${r.done}/${r.steps}`}</span>
                      <span className="muted small">{relativeTime(r.created_at)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <FoldersPanel />
          <AppsPanel status={status} reload={load} />
        </aside>
      </div>
    </div>
  );
}
