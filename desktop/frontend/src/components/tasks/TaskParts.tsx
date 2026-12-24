// Shared task UI: quick add with a live "how I understood it" preview, task rows,
// the task editor, and reminders that need attention.

import {
  AlarmClock, Bell, BellRing, Check, CircleDot, Clock, FolderKanban, Pencil, Plus, Repeat, Target, Trash2,
  TriangleAlert, X,
} from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../../services/api";
import { addDays, dueLabel, formatDateTime, isoDay, minutesLabel, toLocalInput } from "../../services/format";
import type { AttentionReminder, Goal, Priority, Project, Task, TaskDraft, TaskPreview } from "../../services/types";
import { ErrorMessage } from "../ui";

export const PRIORITIES: { id: Priority; label: string }[] = [
  { id: "none", label: "No priority" },
  { id: "low", label: "Low" },
  { id: "medium", label: "Medium" },
  { id: "high", label: "High" },
];

export const REPEATS: { rule: string | null; label: string }[] = [
  { rule: null, label: "Doesn't repeat" },
  { rule: "FREQ=DAILY", label: "Every day" },
  { rule: "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", label: "Every weekday" },
  { rule: "FREQ=WEEKLY", label: "Every week" },
  { rule: "FREQ=WEEKLY;INTERVAL=2", label: "Every 2 weeks" },
  { rule: "FREQ=MONTHLY", label: "Every month" },
  { rule: "FREQ=YEARLY", label: "Every year" },
];

export function PriorityBadge({ priority }: { priority: Priority }) {
  if (priority === "none") return null;
  return <span className={`prio prio-${priority}`} title={`${priority} priority`}>{priority}</span>;
}

function errorText(e: unknown) {
  return e instanceof Error ? e.message : String(e);
}

// ---- quick add --------------------------------------------------------------------
export function QuickAdd({ projectId, goalId, onCreated, placeholder, autoFocus }: {
  projectId?: number;
  goalId?: number;
  onCreated: (t: Task) => void;
  placeholder?: string;
  autoFocus?: boolean;
}) {
  const [text, setText] = useState("");
  const [preview, setPreview] = useState<TaskPreview | null>(null);
  const [draft, setDraft] = useState<TaskDraft | null>(null);
  const [remind, setRemind] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const seq = useRef(0);

  useEffect(() => {
    const value = text.trim();
    if (!value) {
      setPreview(null);
      setDraft(null);
      return;
    }
    const id = ++seq.current;
    const t = setTimeout(() => {
      api.parseTask(value).then((p) => {
        if (id !== seq.current) return;
        setPreview(p);
        setDraft(p.task);
        setRemind(p.reminders.length > 0);
        setError(null);
      }).catch((e) => id === seq.current && setError(errorText(e)));
    }, 250);
    return () => clearTimeout(t);
  }, [text]);

  const set = <K extends keyof TaskDraft>(k: K, v: TaskDraft[K]) => setDraft((d) => (d ? { ...d, [k]: v } : d));

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!draft || !preview || !draft.title.trim()) return;
    setSaving(true);
    setError(null);
    try {
      // The parsed project is used unless this list belongs to a project already.
      const parsedProject = preview.project;
      const task = await api.createTask({
        ...draft,
        title: draft.title.trim(),
        project_id: draft.project_id ?? (parsedProject ? null : projectId ?? null),
        new_project: parsedProject?.new && !draft.project_id ? parsedProject.name : null,
        goal_id: goalId ?? null,
        remind_at_due: remind && !!draft.due_date,
        source: "typed",
      });
      setText("");
      onCreated(task);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSaving(false);
    }
  };

  const changed = preview && draft && (draft.due_date !== preview.task.due_date || draft.due_time !== preview.task.due_time);

  return (
    <form className="quick-add" onSubmit={save} data-quick-add>
      <div className="quick-add-bar">
        <Plus size={16} aria-hidden className="muted" />
        <input className="input" value={text} onChange={(e) => setText(e.target.value)} autoFocus={autoFocus}
          aria-label="New task" maxLength={500}
          placeholder={placeholder ?? "Add a task, e.g. “remind me tomorrow at 9 AM to call the dentist”"} />
        <button className="btn btn-primary" disabled={!draft || saving || !draft.title.trim()} data-quick-save>
          {saving ? "Saving…" : "Add"}
        </button>
      </div>
      {error && <ErrorMessage message={error} />}
      {preview && draft && (
        <div className="task-preview" data-task-preview>
          <p className="muted small">This is how it was understood. Change anything before you add it.</p>
          <div className="preview-grid">
            <label className="span-2">Title
              <input className="input" value={draft.title} onChange={(e) => set("title", e.target.value)} data-preview-title />
            </label>
            <label>Date
              <input className="input" type="date" value={draft.due_date ?? ""}
                onChange={(e) => set("due_date", e.target.value || null)} data-preview-date />
            </label>
            <label>Time
              <input className="input" type="time" value={draft.due_time ?? ""} disabled={!draft.due_date}
                onChange={(e) => set("due_time", e.target.value || null)} data-preview-time />
            </label>
            <label>Priority
              <select className="input" value={draft.priority} onChange={(e) => set("priority", e.target.value as Priority)}>
                {PRIORITIES.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
              </select>
            </label>
            <label className="check">
              <input type="checkbox" checked={remind && !!draft.due_date} disabled={!draft.due_date}
                onChange={(e) => setRemind(e.target.checked)} data-preview-remind />
              <Bell size={14} aria-hidden /> Remind me{draft.due_date && !draft.due_time ? " (at your default time)" : ""}
            </label>
          </div>
          <div className="chips">
            {draft.recurrence && (
              <span className="chip"><Repeat size={13} aria-hidden /> {preview.recurrence_text ?? "Repeats"}
                <button type="button" className="chip-x" aria-label="Don't repeat"
                  onClick={() => set("recurrence", null)}><X size={12} /></button>
              </span>
            )}
            {preview.project && !(!draft.project_id && !preview.project.new) && (
              <span className="chip"><FolderKanban size={13} aria-hidden /> {preview.project.name}
                {preview.project.new && <span className="muted"> (new project)</span>}</span>
            )}
            {draft.estimate_minutes && <span className="chip"><Clock size={13} aria-hidden /> {minutesLabel(draft.estimate_minutes)}</span>}
            {preview.matched.map((m) => (
              <span key={m.text} className="chip chip-matched" title={m.meaning}>“{m.text}” → {m.meaning}</span>
            ))}
          </div>
          {preview.warnings.length > 0 && (
            <ul className="preview-warnings" data-preview-warnings>
              {preview.warnings.map((w) => <li key={w}><TriangleAlert size={13} aria-hidden /> {w}</li>)}
            </ul>
          )}
          {changed && remind && <p className="muted small">The reminder follows the date and time you set.</p>}
        </div>
      )}
    </form>
  );
}

// ---- rows ---------------------------------------------------------------------------
export function TaskRow({ task, today, onChanged, onNext, projects, goals, showProject = true }: {
  task: Task;
  today: string;
  onChanged: () => void;
  onNext?: (next: Task) => void;
  projects: Project[];
  goals: Goal[];
  showProject?: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const done = task.status === "done" || task.status === "cancelled";
  const pendingReminders = task.reminders.filter((r) => !r.delivered);

  const toggle = async () => {
    setBusy(true);
    setError(null);
    try {
      if (done) await api.reopenTask(task.id);
      else {
        const r = await api.completeTask(task.id);
        if (r.next) onNext?.(r.next);
      }
      onChanged();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className={`task-row${done ? " is-done" : ""}${task.overdue ? " is-overdue" : ""}`} data-task-id={task.id}
      data-task-title={task.title}>
      <div className="task-line">
        <button className={`task-check${done ? " checked" : ""}`} onClick={toggle} disabled={busy}
          aria-label={done ? `Mark “${task.title}” not done` : `Complete “${task.title}”`} data-complete>
          {done && <Check size={13} aria-hidden />}
        </button>
        <button className="task-main" onClick={() => setEditing((v) => !v)} aria-expanded={editing}>
          <span className="task-title">{task.title}</span>
          <span className="task-meta">
            {task.due_date && <span className={task.overdue ? "text-error" : ""}>{task.overdue ? "Overdue · " : ""}{dueLabel(task, today)}</span>}
            {task.recurrence_text && <span title={task.recurrence_text}><Repeat size={12} aria-hidden /> {task.recurrence_text}</span>}
            {pendingReminders.length > 0 && (
              <span title={pendingReminders.map((r) => formatDateTime(r.remind_at)).join(", ")}><Bell size={12} aria-hidden /> {formatDateTime(pendingReminders[0].remind_at)}</span>
            )}
            {task.estimate_minutes && <span><Clock size={12} aria-hidden /> {minutesLabel(task.estimate_minutes)}</span>}
            {showProject && task.project_name && <span><FolderKanban size={12} aria-hidden /> {task.project_name}</span>}
            {task.goal_title && <span><Target size={12} aria-hidden /> {task.goal_title}</span>}
            {task.status === "in_progress" && <span><CircleDot size={12} aria-hidden /> in progress</span>}
            {task.status === "cancelled" && <span>cancelled</span>}
          </span>
        </button>
        <PriorityBadge priority={task.priority} />
        <button className="icon-btn" onClick={() => setEditing((v) => !v)} aria-label={`Edit “${task.title}”`}>
          <Pencil size={14} />
        </button>
      </div>
      {error && <ErrorMessage message={error} />}
      {editing && (
        <TaskEditor task={task} projects={projects} goals={goals}
          onSaved={() => { setEditing(false); onChanged(); }} onCancel={() => setEditing(false)} />
      )}
    </li>
  );
}

export function TaskEditor({ task, projects, goals, onSaved, onCancel }: {
  task: Task;
  projects: Project[];
  goals: Goal[];
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [f, setF] = useState({
    title: task.title, notes: task.notes ?? "", priority: task.priority, status: task.status,
    due_date: task.due_date ?? "", due_time: task.due_time ?? "", recurrence: task.recurrence,
    project_id: task.project_id, goal_id: task.goal_id, estimate_minutes: task.estimate_minutes ?? "",
  });
  const [newReminder, setNewReminder] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const knownRepeat = REPEATS.some((r) => r.rule === f.recurrence);

  const run = async (fn: () => Promise<unknown>, close = true) => {
    setSaving(true);
    setError(null);
    try {
      await fn();
      if (close) onSaved();
      return true;
    } catch (e) {
      setError(errorText(e));
      return false;
    } finally {
      setSaving(false);
    }
  };

  const save = (e: FormEvent) => {
    e.preventDefault();
    void run(() => api.updateTask(task.id, {
      title: f.title.trim(), notes: f.notes.trim() || null, priority: f.priority, status: f.status,
      due_date: f.due_date || null, due_time: f.due_date ? f.due_time || null : null,
      recurrence: f.due_date ? f.recurrence : null, project_id: f.project_id, goal_id: f.goal_id,
      estimate_minutes: f.estimate_minutes === "" ? null : Number(f.estimate_minutes),
    }));
  };

  return (
    <form className="task-editor" onSubmit={save} data-task-editor>
      <div className="preview-grid">
        <label className="span-2">Title
          <input className="input" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} required maxLength={300} />
        </label>
        <label>Date
          <input className="input" type="date" value={f.due_date} onChange={(e) => setF({ ...f, due_date: e.target.value })} />
        </label>
        <label>Time
          <input className="input" type="time" value={f.due_time} disabled={!f.due_date}
            onChange={(e) => setF({ ...f, due_time: e.target.value })} />
        </label>
        <label>Repeats
          <select className="input" value={knownRepeat ? f.recurrence ?? "" : "custom"} disabled={!f.due_date}
            onChange={(e) => e.target.value !== "custom" && setF({ ...f, recurrence: e.target.value || null })}>
            {REPEATS.map((r) => <option key={r.label} value={r.rule ?? ""}>{r.label}</option>)}
            {!knownRepeat && <option value="custom">{task.recurrence_text ?? "Custom"}</option>}
          </select>
        </label>
        <label>Priority
          <select className="input" value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value as Priority })}>
            {PRIORITIES.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
          </select>
        </label>
        <label>Project
          <select className="input" value={f.project_id ?? ""} onChange={(e) => setF({ ...f, project_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">None</option>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <label>Goal
          <select className="input" value={f.goal_id ?? ""} onChange={(e) => setF({ ...f, goal_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">None</option>
            {goals.filter((g) => g.kind === "tasks" || g.id === f.goal_id).map((g) => <option key={g.id} value={g.id}>{g.title}</option>)}
          </select>
        </label>
        <label>Estimate (minutes)
          <input className="input" type="number" min={1} max={10000} value={f.estimate_minutes}
            onChange={(e) => setF({ ...f, estimate_minutes: e.target.value === "" ? "" : Number(e.target.value) })} />
        </label>
        <label>Status
          <select className="input" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value as Task["status"] })}>
            <option value="todo">To do</option>
            <option value="in_progress">In progress</option>
            <option value="done">Done</option>
            <option value="cancelled">Cancelled</option>
          </select>
        </label>
        <label className="span-2">Notes
          <textarea className="textarea" rows={2} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} maxLength={4000} />
        </label>
      </div>
      {f.status === "done" && task.recurrence && task.status !== "done" && (
        <p className="muted small">Use the tick to complete a repeating task, so its next occurrence is created.</p>
      )}

      <div className="reminder-list">
        <strong className="small">Reminders</strong>
        {task.reminders.length === 0 && <span className="muted small">None</span>}
        <ul>
          {task.reminders.map((r) => (
            <li key={r.id}>
              <Bell size={13} aria-hidden /> {formatDateTime(r.remind_at)}
              <span className="muted small">{r.delivered ? (r.dismissed ? " · done" : " · went off") : ""}</span>
              <button type="button" className="icon-btn" aria-label="Remove reminder"
                onClick={() => run(() => api.deleteReminder(r.id))}><X size={13} /></button>
            </li>
          ))}
        </ul>
        <div className="inline-form">
          <input className="input" type="datetime-local" value={newReminder} aria-label="New reminder time"
            min={toLocalInput(new Date().toISOString())} onChange={(e) => setNewReminder(e.target.value)} />
          <button type="button" className="btn btn-sm" disabled={!newReminder || saving}
            onClick={() => run(() => api.addReminder(task.id, new Date(newReminder).toISOString()))}>
            <AlarmClock size={14} aria-hidden /> Add reminder
          </button>
        </div>
      </div>

      {error && <ErrorMessage message={error} />}
      <div className="row-actions">
        <button className="btn btn-primary btn-sm" disabled={saving}>Save</button>
        <button type="button" className="btn btn-sm" onClick={onCancel}>Cancel</button>
        <span className="push-right" />
        {confirmDelete ? (
          <>
            <span className="small">Delete this task and its reminders?</span>
            <button type="button" className="btn btn-sm btn-danger" onClick={() => run(() => api.deleteTask(task.id))}>Delete</button>
            <button type="button" className="btn btn-sm" onClick={() => setConfirmDelete(false)}>Keep</button>
          </>
        ) : (
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setConfirmDelete(true)}>
            <Trash2 size={14} aria-hidden /> Delete
          </button>
        )}
      </div>
    </form>
  );
}

// ---- reminders that went off -----------------------------------------------------
export function AttentionList({ items, onChanged }: { items: AttentionReminder[]; onChanged: () => void }) {
  const [error, setError] = useState<string | null>(null);
  if (items.length === 0) return null;
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      onChanged();
    } catch (e) {
      setError(errorText(e));
    }
  };
  const tomorrow9 = () => {
    const d = new Date(`${addDays(isoDay(new Date()), 1)}T09:00`);
    return d.toISOString();
  };
  return (
    <section className="attention" data-attention>
      <h2><BellRing size={16} aria-hidden /> Reminders</h2>
      {error && <ErrorMessage message={error} />}
      <ul>
        {items.map((r) => (
          <li key={r.id} data-attention-id={r.id}>
            <div>
              <strong>{r.title}</strong>
              <span className="muted small"> · went off {formatDateTime(r.fired_at ?? r.remind_at)}</span>
            </div>
            <div className="row-actions">
              <button className="btn btn-sm" onClick={() => run(() => api.snoozeReminder(r.id, { minutes: 10 }))}>10 min</button>
              <button className="btn btn-sm" onClick={() => run(() => api.snoozeReminder(r.id, { minutes: 60 }))}>1 hour</button>
              <button className="btn btn-sm" onClick={() => run(() => api.snoozeReminder(r.id, { until: tomorrow9() }))}>Tomorrow 9 am</button>
              <button className="btn btn-sm btn-primary" onClick={() => run(() => api.completeTask(r.task_id))}>
                <Check size={14} aria-hidden /> Done
              </button>
              <button className="btn btn-ghost btn-sm" onClick={() => run(() => api.dismissReminder(r.id))}>Dismiss</button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function NextOccurrence({ task, onClose }: { task: Task; onClose: () => void }) {
  return (
    <div className="banner" role="status" data-next-occurrence>
      <Repeat size={15} aria-hidden /> Done. Next “{task.title}”: <strong>{dueLabel(task)}</strong>
      <button className="icon-btn push-right" onClick={onClose} aria-label="Close"><X size={14} /></button>
    </div>
  );
}

export function ProjectLink({ id, name }: { id: number; name: string }) {
  return <Link to={`/projects/${id}`} className="list-link">{name}</Link>;
}
