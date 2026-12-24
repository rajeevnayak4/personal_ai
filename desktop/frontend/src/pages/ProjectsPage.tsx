import { ArrowLeft, Check, FolderKanban, Pencil, Plus, Target, Trash2, Trophy } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { PRIORITIES, PriorityBadge, QuickAdd, TaskRow } from "../components/tasks/TaskParts";
import { Card, EmptyState, ErrorMessage, PageHeader, Spinner } from "../components/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { dayLabel, formatDateTime, isoDay } from "../services/format";
import type { Goal, GoalDetail, Priority, Project, ProjectStatus } from "../services/types";

const STATUSES: { id: ProjectStatus; label: string }[] = [
  { id: "active", label: "Active" },
  { id: "paused", label: "Paused" },
  { id: "completed", label: "Completed" },
  { id: "archived", label: "Archived" },
];

function msg(e: unknown) {
  return e instanceof Error ? e.message : String(e);
}

export function Meter({ percent, label }: { percent: number; label?: string }) {
  return (
    <div className="progress" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}
      aria-label={label ?? "Progress"}>
      <div className="progress-fill" style={{ width: `${Math.max(0, Math.min(100, percent))}%` }} />
    </div>
  );
}

export function ProjectsPage() {
  const { id } = useParams();
  return id ? <ProjectView id={Number(id)} /> : <ProjectList />;
}

// ---- list ------------------------------------------------------------------------
function ProjectForm({ initial, onSubmit, onCancel, submitLabel }: {
  initial?: Partial<Project>;
  onSubmit: (v: { name: string; description: string | null; priority: Priority; target_date: string | null }) => Promise<void>;
  onCancel: () => void;
  submitLabel: string;
}) {
  const [name, setName] = useState(initial?.name ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [priority, setPriority] = useState<Priority>(initial?.priority ?? "none");
  const [target, setTarget] = useState(initial?.target_date ?? "");
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await onSubmit({ name: name.trim(), description: description.trim() || null, priority, target_date: target || null });
    } catch (err) {
      setError(msg(err));
    }
  };
  return (
    <form className="stack-tight project-form" onSubmit={submit} data-project-form>
      <div className="preview-grid">
        <label className="span-2">Name
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} autoFocus />
        </label>
        <label>Priority
          <select className="input" value={priority} onChange={(e) => setPriority(e.target.value as Priority)}>
            {PRIORITIES.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
          </select>
        </label>
        <label>Target date
          <input className="input" type="date" value={target} onChange={(e) => setTarget(e.target.value)} />
        </label>
        <label className="span-2">Description
          <textarea className="textarea" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={4000} />
        </label>
      </div>
      {error && <ErrorMessage message={error} />}
      <div className="row-actions">
        <button className="btn btn-primary btn-sm">{submitLabel}</button>
        <button type="button" className="btn btn-sm" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

function ProjectList() {
  const [archived, setArchived] = useState(false);
  const projects = useApi(() => api.projects(archived), [archived]);
  const goals = useApi(() => api.goals(), []);
  const [adding, setAdding] = useState(false);
  const navigate = useNavigate();
  const today = isoDay(new Date());

  return (
    <div className="page" data-page="projects">
      <PageHeader title="Projects" subtitle="Projects with their tasks, and goals you're working towards.">
        <button className="btn btn-primary" onClick={() => setAdding(true)} data-new-project><Plus size={15} aria-hidden /> New project</button>
      </PageHeader>
      {adding && (
        <Card title="New project">
          <ProjectForm submitLabel="Create project" onCancel={() => setAdding(false)}
            onSubmit={async (v) => { const p = await api.createProject(v); navigate(`/projects/${p.id}`); }} />
        </Card>
      )}
      <div className="tasks-layout">
        <div>
          {projects.error && <ErrorMessage message={projects.error} onRetry={projects.reload} />}
          {projects.loading && !projects.data && <Spinner />}
          {projects.data?.length === 0 && (
            <EmptyState>No projects yet. Create one, or add a task with a tag like “#garden” to start one.</EmptyState>
          )}
          <ul className="project-list">
            {projects.data?.map((p) => (
              <li key={p.id} className={`project-card status-${p.status}`} data-project-id={p.id}>
                <Link to={`/projects/${p.id}`} className="project-link">
                  <div className="project-top">
                    <FolderKanban size={16} aria-hidden />
                    <strong>{p.name}</strong>
                    <PriorityBadge priority={p.priority} />
                    {p.status !== "active" && <span className="badge">{p.status}</span>}
                    <span className="muted small push-right">
                      {p.target_date ? `Due ${dayLabel(p.target_date, today)}` : ""}
                    </span>
                  </div>
                  <Meter percent={p.progress.percent} label={`${p.name} progress`} />
                  <div className="muted small">
                    {p.progress.total === 0 ? "No tasks yet" : `${p.progress.done} of ${p.progress.total} tasks done (${p.progress.percent}%)`}
                    {p.progress.overdue > 0 && <span className="text-error"> · {p.progress.overdue} overdue</span>}
                    {p.progress.next_due && <> · next due {dayLabel(p.progress.next_due, today)}</>}
                  </div>
                </Link>
              </li>
            ))}
          </ul>
          <label className="check small top-gap">
            <input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show archived projects
          </label>
        </div>
        <aside className="tasks-side">
          <Goals goals={goals.data ?? []} loading={goals.loading && !goals.data} error={goals.error}
            onChanged={goals.reload} projects={projects.data ?? []} />
        </aside>
      </div>
    </div>
  );
}

// ---- one project ----------------------------------------------------------------
function ProjectView({ id }: { id: number }) {
  const p = useApi(() => api.project(id), [id]);
  const projects = useApi(() => api.projects(), []);
  const goals = useApi(() => api.goals(), []);
  const [editing, setEditing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [showDone, setShowDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const navigate = useNavigate();
  const today = isoDay(new Date());

  if (p.error) return <div className="page"><Link to="/projects" className="back-link"><ArrowLeft size={14} /> Projects</Link><ErrorMessage message={p.error} onRetry={p.reload} /></div>;
  if (!p.data) return <div className="page"><Spinner /></div>;
  const proj = p.data;
  const open = proj.tasks.filter((t) => t.status === "todo" || t.status === "in_progress");
  const closed = proj.tasks.filter((t) => !open.includes(t));
  const reload = () => { p.reload(); goals.reload(); };
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      reload();
    } catch (e) {
      setError(msg(e));
    }
  };

  return (
    <div className="page" data-page="project">
      <Link to="/projects" className="back-link"><ArrowLeft size={14} aria-hidden /> Projects</Link>
      {editing ? (
        <Card title="Edit project">
          <ProjectForm initial={proj} submitLabel="Save" onCancel={() => setEditing(false)}
            onSubmit={async (v) => { await api.updateProject(id, v); setEditing(false); reload(); }} />
        </Card>
      ) : (
        <PageHeader title={proj.name} subtitle={proj.description ?? undefined}>
          <select className="input" value={proj.status} aria-label="Project status"
            onChange={(e) => run(() => api.updateProject(id, { status: e.target.value as ProjectStatus }))}>
            {STATUSES.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
          </select>
          <select className="input" value={proj.priority} aria-label="Project priority"
            onChange={(e) => run(() => api.updateProject(id, { priority: e.target.value as Priority }))}>
            {PRIORITIES.map((x) => <option key={x.id} value={x.id}>{x.id === "none" ? "No priority" : `${x.label} priority`}</option>)}
          </select>
          <button className="btn btn-sm" onClick={() => setEditing(true)}><Pencil size={14} aria-hidden /> Edit</button>
        </PageHeader>
      )}
      {error && <ErrorMessage message={error} />}

      <div className="project-summary">
        <Meter percent={proj.progress.percent} label="Project progress" />
        <span className="small" data-project-progress>
          {proj.progress.done} of {proj.progress.total} tasks done ({proj.progress.percent}%)
          {proj.progress.overdue > 0 && <span className="text-error"> · {proj.progress.overdue} overdue</span>}
          {proj.target_date && <> · target {dayLabel(proj.target_date, today)}</>}
        </span>
      </div>

      <div className="tasks-layout">
        <div>
          <QuickAdd projectId={id} onCreated={reload} placeholder={`Add a task to ${proj.name}`} />
          {open.length === 0 ? <EmptyState>No open tasks in this project.</EmptyState> : (
            <ul className="task-list">
              {open.map((t) => <TaskRow key={t.id} task={t} today={today} onChanged={reload} showProject={false}
                projects={projects.data ?? []} goals={(goals.data ?? []).filter((g) => g.status === "active")} />)}
            </ul>
          )}
          {closed.length > 0 && (
            <>
              <button className="link-btn top-gap" onClick={() => setShowDone((v) => !v)}>
                {showDone ? "Hide" : "Show"} {closed.length} finished task{closed.length === 1 ? "" : "s"}
              </button>
              {showDone && (
                <ul className="task-list">
                  {closed.map((t) => <TaskRow key={t.id} task={t} today={today} onChanged={reload} showProject={false}
                    projects={projects.data ?? []} goals={goals.data ?? []} />)}
                </ul>
              )}
            </>
          )}
          <div className="danger-zone top-gap">
            {confirmDelete ? (
              <div className="row-actions">
                <span className="small">Delete “{proj.name}”?</span>
                <button className="btn btn-sm" onClick={() => run(async () => { await api.deleteProject(id); navigate("/projects"); })}>
                  Delete project, keep its tasks
                </button>
                <button className="btn btn-sm btn-danger" onClick={() => run(async () => { await api.deleteProject(id, true); navigate("/projects"); })}>
                  Delete project and its {proj.tasks.length} task{proj.tasks.length === 1 ? "" : "s"}
                </button>
                <button className="btn btn-sm" onClick={() => setConfirmDelete(false)}>Cancel</button>
              </div>
            ) : (
              <button className="btn btn-ghost btn-sm" onClick={() => setConfirmDelete(true)}><Trash2 size={14} aria-hidden /> Delete project</button>
            )}
          </div>
        </div>
        <aside className="tasks-side">
          <Goals goals={proj.goals} projectId={id} onChanged={reload} projects={projects.data ?? []} />
        </aside>
      </div>
    </div>
  );
}

// ---- goals -------------------------------------------------------------------------
function Goals({ goals, projectId, onChanged, loading, error, projects }: {
  goals: Goal[];
  projectId?: number;
  onChanged: () => void;
  loading?: boolean;
  error?: string | null;
  projects: Project[];
}) {
  const [adding, setAdding] = useState(false);
  const active = goals.filter((g) => g.status === "active");
  const closed = goals.filter((g) => g.status !== "active");
  return (
    <Card title="Goals" icon={<Target size={16} aria-hidden />}
      action={<button className="btn btn-sm" onClick={() => setAdding(true)} data-new-goal><Plus size={14} aria-hidden /> Goal</button>}>
      {error && <ErrorMessage message={error} />}
      {loading && <Spinner />}
      {adding && <GoalForm projectId={projectId} projects={projects} onDone={() => { setAdding(false); onChanged(); }} onCancel={() => setAdding(false)} />}
      {!loading && goals.length === 0 && !adding && (
        <EmptyState>No goals yet. A goal is measured by its linked tasks, or by a number you update (e.g. kilometres run, money saved).</EmptyState>
      )}
      <ul className="goal-list">
        {active.map((g) => <GoalItem key={g.id} goal={g} onChanged={onChanged} />)}
      </ul>
      {closed.length > 0 && (
        <details className="top-gap">
          <summary className="small muted">{closed.length} achieved or abandoned</summary>
          <ul className="goal-list">{closed.map((g) => <GoalItem key={g.id} goal={g} onChanged={onChanged} />)}</ul>
        </details>
      )}
    </Card>
  );
}

function GoalForm({ projectId, projects, onDone, onCancel }: {
  projectId?: number; projects: Project[]; onDone: () => void; onCancel: () => void;
}) {
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState<"tasks" | "numeric">("tasks");
  const [target, setTarget] = useState("");
  const [unit, setUnit] = useState("");
  const [date, setDate] = useState("");
  const [project, setProject] = useState<number | null>(projectId ?? null);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.createGoal({ title: title.trim(), kind, target_value: kind === "numeric" ? Number(target) : null,
        unit: kind === "numeric" ? unit.trim() || null : null, target_date: date || null, project_id: project });
      onDone();
    } catch (err) {
      setError(msg(err));
    }
  };
  return (
    <form className="stack-tight goal-form" onSubmit={submit} data-goal-form>
      <input className="input" placeholder="Goal, e.g. Run a half marathon" value={title} onChange={(e) => setTitle(e.target.value)}
        required maxLength={200} autoFocus aria-label="Goal title" />
      <div className="segmented" role="group" aria-label="How it's measured">
        <button type="button" className={kind === "tasks" ? "selected" : ""} onClick={() => setKind("tasks")}>By its tasks</button>
        <button type="button" className={kind === "numeric" ? "selected" : ""} onClick={() => setKind("numeric")}>By a number</button>
      </div>
      {kind === "numeric" && (
        <div className="inline-form">
          <input className="input" type="number" min={0} step="any" placeholder="Target" value={target}
            onChange={(e) => setTarget(e.target.value)} required aria-label="Target value" />
          <input className="input" placeholder="Unit (km, $, books…)" value={unit} onChange={(e) => setUnit(e.target.value)} maxLength={30} aria-label="Unit" />
        </div>
      )}
      <div className="inline-form">
        <label className="small">By <input className="input" type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
        {projectId === undefined && (
          <select className="input" value={project ?? ""} onChange={(e) => setProject(e.target.value ? Number(e.target.value) : null)} aria-label="Project">
            <option value="">No project</option>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        )}
      </div>
      {kind === "tasks" && <p className="muted small">Link tasks to this goal from a task's edit panel.</p>}
      {error && <ErrorMessage message={error} />}
      <div className="row-actions">
        <button className="btn btn-primary btn-sm">Add goal</button>
        <button type="button" className="btn btn-sm" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

function fmt(n: number) {
  return Number.isInteger(n) ? String(n) : n.toFixed(2).replace(/0+$/, "");
}

function GoalItem({ goal, onChanged }: { goal: Goal; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<GoalDetail | null>(null);
  const [amount, setAmount] = useState("");
  const [mode, setMode] = useState<"add" | "value">("add");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const today = isoDay(new Date());

  const load = async () => setDetail(await api.goal(goal.id));
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      onChanged();
      if (open) await load();
    } catch (e) {
      setError(msg(e));
    }
  };
  const toggle = async () => {
    const next = !open;
    setOpen(next);
    if (next) await load().catch((e) => setError(msg(e)));
  };
  const numeric = goal.kind === "numeric";
  const label = numeric
    ? `${fmt(goal.current_value)} of ${fmt(goal.target_value ?? 0)}${goal.unit ? ` ${goal.unit}` : ""}`
    : goal.progress.total ? `${goal.progress.done} of ${goal.progress.total} tasks` : "No tasks linked yet";

  return (
    <li className={`goal-item status-${goal.status}`} data-goal-id={goal.id}>
      <button className="goal-head" onClick={toggle} aria-expanded={open}>
        <span className="goal-title">{goal.status === "achieved" && <Trophy size={13} aria-hidden />} {goal.title}</span>
        <span className="muted small">{goal.target_date ? dayLabel(goal.target_date, today) : ""}</span>
      </button>
      <Meter percent={goal.progress.percent} label={`${goal.title} progress`} />
      <div className="small muted" data-goal-progress>{label} ({goal.progress.percent}%)
        {goal.project_name && <> · {goal.project_name}</>}
      </div>
      {goal.reached && goal.status === "active" && (
        <div className="goal-reached small">
          Target reached. <button className="link-btn" onClick={() => run(() => api.updateGoal(goal.id, { status: "achieved" }))}>Mark achieved</button>
        </div>
      )}
      {error && <ErrorMessage message={error} />}
      {open && (
        <div className="goal-detail">
          {numeric && goal.status === "active" && (
            <form className="inline-form" onSubmit={(e) => {
              e.preventDefault();
              const n = Number(amount);
              void run(() => api.recordGoalProgress(goal.id, mode === "add" ? { add: n, note } : { value: n, note }))
                .then(() => { setAmount(""); setNote(""); });
            }}>
              <select className="input" value={mode} onChange={(e) => setMode(e.target.value as "add" | "value")} aria-label="Progress type">
                <option value="add">Add</option>
                <option value="value">Set total to</option>
              </select>
              <input className="input" type="number" step="any" value={amount} onChange={(e) => setAmount(e.target.value)} required
                aria-label="Amount" placeholder={goal.unit ?? "amount"} />
              <input className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Note (optional)" maxLength={300} aria-label="Note" />
              <button className="btn btn-sm btn-primary"><Check size={13} aria-hidden /> Log</button>
            </form>
          )}
          {detail && numeric && detail.history.length > 0 && (
            <ul className="goal-history">
              {[...detail.history].reverse().map((h) => (
                <li key={h.id}><span>{fmt(h.value)}{goal.unit ? ` ${goal.unit}` : ""}{h.note ? ` · ${h.note}` : ""}</span>
                  <span className="muted small">{formatDateTime(h.created_at)}</span></li>
              ))}
            </ul>
          )}
          {detail && !numeric && (
            detail.tasks.length === 0 ? <p className="muted small">No linked tasks. Open a task and choose this goal.</p> : (
              <ul className="goal-history">
                {detail.tasks.map((t) => <li key={t.id}><span className={t.status === "done" ? "muted" : ""}>{t.status === "done" ? "✓ " : ""}{t.title}</span></li>)}
              </ul>
            )
          )}
          {goal.notes && <p className="small">{goal.notes}</p>}
          <div className="row-actions">
            {goal.status === "active" ? (
              <>
                <button className="btn btn-sm" onClick={() => run(() => api.updateGoal(goal.id, { status: "achieved" }))}><Trophy size={13} aria-hidden /> Achieved</button>
                <button className="btn btn-sm" onClick={() => run(() => api.updateGoal(goal.id, { status: "abandoned" }))}>Abandon</button>
              </>
            ) : (
              <button className="btn btn-sm" onClick={() => run(() => api.updateGoal(goal.id, { status: "active" }))}>Reopen</button>
            )}
            {confirmDelete ? (
              <span className="push-right row-actions">
                <span className="small">Delete this goal? Its tasks are kept.</span>
                <button className="btn btn-sm btn-danger" onClick={() => run(() => api.deleteGoal(goal.id))}>Delete</button>
                <button className="btn btn-sm" onClick={() => setConfirmDelete(false)}>Keep</button>
              </span>
            ) : (
              <button className="btn btn-ghost btn-sm push-right" onClick={() => setConfirmDelete(true)}>
                <Trash2 size={13} aria-hidden /> Delete</button>
            )}
          </div>
        </div>
      )}
    </li>
  );
}
