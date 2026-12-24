import { CalendarDays, ChevronLeft, ChevronRight, ListChecks, Search, Sparkles, Square } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Markdown } from "../components/chat/Markdown";
import { AttentionList, NextOccurrence, QuickAdd, TaskRow } from "../components/tasks/TaskParts";
import { Card, EmptyState, ErrorMessage, PageHeader, Spinner } from "../components/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { addDays, dayLabel, isoDay, minutesLabel, parseDay } from "../services/format";
import type { Agenda, Goal, PlanPeriod, Project, Task, TaskView } from "../services/types";

type Tab = "today" | "upcoming" | "someday" | "done" | "plan";

const TABS: { id: Tab; label: string }[] = [
  { id: "today", label: "Today" },
  { id: "upcoming", label: "Upcoming" },
  { id: "someday", label: "No date" },
  { id: "done", label: "Done" },
  { id: "plan", label: "Plan" },
];

const EMPTY: Record<Exclude<Tab, "plan">, string> = {
  today: "Nothing due today. Add something above, or look at Upcoming.",
  upcoming: "Nothing scheduled after today.",
  someday: "No undated tasks.",
  done: "Nothing completed yet.",
};

function useLookups() {
  const projects = useApi(() => api.projects(), []);
  const goals = useApi(() => api.goals(), []);
  return { projects: projects.data ?? [], goals: (goals.data ?? []).filter((g) => g.status === "active"), reload: () => { projects.reload(); goals.reload(); } };
}

/** Groups tasks under day headings. */
function grouped(tasks: Task[], today: string) {
  const groups: { label: string; tasks: Task[] }[] = [];
  for (const t of tasks) {
    const label = t.overdue && t.due_date && t.due_date <= today ? "Overdue" : t.due_date ? dayLabel(t.due_date, today) : "No date";
    const g = groups.find((x) => x.label === label);
    if (g) g.tasks.push(t);
    else groups.push({ label, tasks: [t] });
  }
  return groups;
}

export function TasksPage() {
  const [params, setParams] = useSearchParams();
  const tab = (TABS.some((t) => t.id === params.get("tab")) ? params.get("tab") : "today") as Tab;
  const [query, setQuery] = useState("");
  const [next, setNext] = useState<Task | null>(null);
  const today = isoDay(new Date());
  const view: TaskView = tab === "plan" ? "open" : query ? "all" : tab;
  const list = useApi(() => (tab === "plan" ? Promise.resolve([] as Task[]) : api.tasks(view, { q: query || undefined })),
    [tab, query, view], 30_000);
  const summary = useApi(() => api.taskSummary(), [], 30_000);
  const { projects, goals, reload: reloadLookups } = useLookups();

  const reload = () => {
    list.reload();
    summary.reload();
  };

  const counts = summary.data;
  return (
    <div className="page" data-page="tasks">
      <PageHeader title="Tasks" subtitle="To-dos, reminders and planning. Everything stays on this Mac." />

      <QuickAdd autoFocus onCreated={() => { reload(); reloadLookups(); }} />
      {next && <NextOccurrence task={next} onClose={() => setNext(null)} />}
      {counts && <AttentionList items={counts.attention} onChanged={reload} />}

      <div className="memory-toolbar">
        <nav className="tabs" aria-label="Task views">
          {TABS.map((t) => (
            <button key={t.id} className={tab === t.id ? "selected" : ""} onClick={() => setParams({ tab: t.id })}
              data-tab={t.id}>
              {t.id === "plan" ? <CalendarDays size={14} aria-hidden /> : null}
              {t.label}
              {t.id === "today" && counts && counts.today + counts.overdue > 0 && (
                <span className="tab-count">{counts.today + counts.overdue}</span>
              )}
            </button>
          ))}
        </nav>
        {tab !== "plan" && (
          <label className="search-box memory-search">
            <Search size={14} aria-hidden />
            <input className="input" placeholder="Search all tasks" value={query} onChange={(e) => setQuery(e.target.value)} />
          </label>
        )}
      </div>

      {tab === "plan" ? (
        <Planner projects={projects} goals={goals} onNext={setNext} />
      ) : (
        <div className="tasks-layout">
          <div>
            {list.error && <ErrorMessage message={list.error} onRetry={list.reload} />}
            {list.loading && !list.data && <Spinner />}
            {list.data && list.data.length === 0 && <EmptyState>{query ? "No tasks match." : EMPTY[tab]}</EmptyState>}
            {list.data && list.data.length > 0 && (tab === "done" || tab === "someday" || query ? (
              <ul className="task-list">
                {list.data.map((t) => <TaskRow key={t.id} task={t} today={today} onChanged={reload} onNext={setNext}
                  projects={projects} goals={goals} />)}
              </ul>
            ) : grouped(list.data, today).map((g) => (
              <section key={g.label} className="task-group">
                <h3 className={g.label === "Overdue" ? "text-error" : ""}>{g.label}</h3>
                <ul className="task-list">
                  {g.tasks.map((t) => <TaskRow key={t.id} task={t} today={today} onChanged={reload} onNext={setNext}
                    projects={projects} goals={goals} />)}
                </ul>
              </section>
            )))}
          </div>
          <aside className="tasks-side">
            <Card title="Next up" icon={<ListChecks size={16} aria-hidden />}>
              {!counts ? <Spinner /> : counts.next_up.length === 0 ? <EmptyState>Nothing open.</EmptyState> : (
                <ol className="next-up">
                  {counts.next_up.map((t) => (
                    <li key={t.id}>
                      <span>{t.title}</span>
                      <span className={`muted small${t.overdue ? " text-error" : ""}`}>
                        {t.overdue ? "overdue" : t.due_date ? dayLabel(t.due_date, today) : t.priority !== "none" ? `${t.priority} priority` : ""}
                      </span>
                    </li>
                  ))}
                </ol>
              )}
              <p className="muted small top-gap">Ordered by what's overdue, what's due soon and priority.</p>
            </Card>
            {counts && counts.upcoming_reminders.length > 0 && (
              <Card title="Coming reminders">
                <ul className="list">
                  {counts.upcoming_reminders.map((r) => (
                    <li key={r.id}><span>{r.title}</span>
                      <span className="muted small">{new Date(r.remind_at).toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" })}</span></li>
                  ))}
                </ul>
              </Card>
            )}
            {counts && <p className="muted small">Times are in {counts.timezone}.</p>}
          </aside>
        </div>
      )}
    </div>
  );
}

// ---- planning -----------------------------------------------------------------------
function shift(period: PlanPeriod, date: string, dir: number) {
  if (period === "day") return addDays(date, dir);
  if (period === "week") return addDays(date, 7 * dir);
  const d = parseDay(date);
  return isoDay(new Date(d.getFullYear(), d.getMonth() + dir, 1));
}

function periodTitle(a: Agenda) {
  const s = parseDay(a.start);
  if (a.period === "day") return s.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  if (a.period === "month") return s.toLocaleDateString(undefined, { month: "long", year: "numeric" });
  const e = parseDay(a.end);
  return `${s.toLocaleDateString(undefined, { day: "numeric", month: "short" })} – ${e.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}`;
}

function Planner({ projects, goals, onNext }: { projects: Project[]; goals: Goal[]; onNext: (t: Task) => void }) {
  const [period, setPeriod] = useState<PlanPeriod>("day");
  const [date, setDate] = useState(isoDay(new Date()));
  const agenda = useApi(() => api.agenda(period, date), [period, date]);
  const a = agenda.data;
  const today = isoDay(new Date());

  return (
    <div className="planner" data-planner>
      <div className="planner-bar">
        <div className="segmented" role="group" aria-label="Plan period">
          {(["day", "week", "month"] as PlanPeriod[]).map((p) => (
            <button key={p} className={period === p ? "selected" : ""} onClick={() => setPeriod(p)} data-period={p}>
              {p === "day" ? "Day" : p === "week" ? "Week" : "Month"}
            </button>
          ))}
        </div>
        <button className="icon-btn" onClick={() => setDate(shift(period, date, -1))} aria-label="Previous"><ChevronLeft size={16} /></button>
        <button className="btn btn-sm" onClick={() => setDate(today)}>Today</button>
        <button className="icon-btn" onClick={() => setDate(shift(period, date, 1))} aria-label="Next"><ChevronRight size={16} /></button>
        {a && <h2 className="planner-title">{periodTitle(a)}</h2>}
      </div>
      {agenda.error && <ErrorMessage message={agenda.error} onRetry={agenda.reload} />}
      {!a && agenda.loading && <Spinner />}
      {a && a.period === period && (
        <>
          <p className="muted small" data-plan-stats>
            {a.stats.open} open · {a.stats.completed_in_period} completed
            {a.stats.overdue > 0 && <> · <span className="text-error">{a.stats.overdue} overdue</span></>}
            {a.stats.estimated_minutes > 0 && <> · about {minutesLabel(a.stats.estimated_minutes)} estimated</>}
          </p>
          <div className="tasks-layout">
            <div>
              {a.overdue.length > 0 && (
                <section className="task-group">
                  <h3 className="text-error">Overdue</h3>
                  <ul className="task-list">
                    {a.overdue.map((t) => <TaskRow key={t.id} task={t} today={today} onChanged={agenda.reload}
                      onNext={onNext} projects={projects} goals={goals} />)}
                  </ul>
                </section>
              )}
              {period === "month" ? <MonthGrid a={a} today={today} onPick={(d) => { setPeriod("day"); setDate(d); }} />
                : a.days.map((d) => (
                  <section key={d.date} className={`task-group${d.date === today ? " is-today" : ""}`}>
                    <h3>{period === "week" ? dayLabel(d.date, today) : "Scheduled"}</h3>
                    {d.tasks.length === 0 ? <p className="muted small">Nothing scheduled.</p> : (
                      <ul className="task-list">
                        {d.tasks.map((t) => <TaskRow key={t.id} task={t} today={today} onChanged={agenda.reload}
                          onNext={onNext} projects={projects} goals={goals} />)}
                      </ul>
                    )}
                  </section>
                ))}
              {a.unscheduled.length > 0 && (
                <section className="task-group">
                  <h3>Important, no date yet</h3>
                  <ul className="task-list">
                    {a.unscheduled.map((t) => <TaskRow key={t.id} task={t} today={today} onChanged={agenda.reload}
                      onNext={onNext} projects={projects} goals={goals} />)}
                  </ul>
                </section>
              )}
              {(a.goals_due.length > 0 || a.projects_due.length > 0) && (
                <section className="task-group">
                  <h3>Targets in this period</h3>
                  <ul className="list">
                    {a.projects_due.map((p) => <li key={`p${p.id}`}><span>Project: {p.name}</span><span className="muted small">{dayLabel(p.target_date!, today)} · {p.progress.percent}%</span></li>)}
                    {a.goals_due.map((g) => <li key={`g${g.id}`}><span>Goal: {g.title}</span><span className="muted small">{dayLabel(g.target_date!, today)} · {g.progress.percent}%</span></li>)}
                  </ul>
                </section>
              )}
            </div>
            <PlanWriter key={`${a.period}:${a.start}`} agenda={a} date={a.start} onSaved={agenda.reload} />
          </div>
        </>
      )}
    </div>
  );
}

function MonthGrid({ a, today, onPick }: { a: Agenda; today: string; onPick: (d: string) => void }) {
  const lead = (parseDay(a.start).getDay() + 6) % 7; // Monday first
  const cells = useMemo<(Agenda["days"][number] | null)[]>(() => [...Array<null>(lead).fill(null), ...a.days], [a, lead]);
  return (
    <div className="month-grid" data-month-grid>
      {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => <div key={d} className="month-head">{d}</div>)}
      {cells.map((d, i) => d === null ? <div key={`x${i}`} /> : (
        <button key={d.date} className={`month-cell${d.date === today ? " is-today" : ""}`} onClick={() => onPick(d.date)}
          aria-label={`${dayLabel(d.date, today)}: ${d.tasks.length} task${d.tasks.length === 1 ? "" : "s"}`}>
          <span className="month-day">{parseDay(d.date).getDate()}</span>
          {d.tasks.slice(0, 3).map((t) => (
            <span key={t.id} className={`month-task${t.status === "done" ? " is-done" : ""} prio-line-${t.priority}`}>{t.title}</span>
          ))}
          {d.tasks.length > 3 && <span className="muted small">+{d.tasks.length - 3} more</span>}
        </button>
      ))}
    </div>
  );
}

function PlanWriter({ agenda, date, onSaved }: { agenda: Agenda; date: string; onSaved: () => void }) {
  const [focus, setFocus] = useState(agenda.plan?.focus ?? "");
  const [content, setContent] = useState(agenda.plan?.content ?? "");
  const [streaming, setStreaming] = useState(false);
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const key = `${agenda.period}:${agenda.start}`;

  useEffect(() => {
    setFocus(agenda.plan?.focus ?? "");
    setContent(agenda.plan?.content ?? "");
    setEditing(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, agenda.plan?.updated_at]);
  useEffect(() => () => abort.current?.abort(), []);

  const total = agenda.days.reduce((n, d) => n + d.tasks.length, 0) + agenda.overdue.length + agenda.unscheduled.length;
  const write = async () => {
    setError(null);
    setStreaming(true);
    setEditing(false);
    setContent("");
    const ctl = new AbortController();
    abort.current = ctl;
    try {
      await api.writePlan({ period: agenda.period, date, focus }, (e) => {
        if (e.type === "token") setContent((c) => c + e.content);
        else if (e.type === "error") setError(e.detail);
        else if (e.type === "done") onSaved();
      }, ctl.signal);
    } catch (e) {
      if (!(e instanceof DOMException && e.name === "AbortError")) setError(e instanceof Error ? e.message : String(e));
    } finally {
      setStreaming(false);
    }
  };
  const save = async () => {
    setError(null);
    try {
      await api.savePlan(agenda.period, date, { content, focus });
      setEditing(false);
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <Card title={`Plan for this ${agenda.period}`} icon={<Sparkles size={16} aria-hidden />} className="plan-card">
      <label className="small">What matters most? (optional)
        <textarea className="textarea" rows={2} value={focus} onChange={(e) => setFocus(e.target.value)} maxLength={4000}
          placeholder="e.g. finish the report before Thursday; keep evenings free" />
      </label>
      <div className="row-actions">
        {streaming ? (
          <button className="btn btn-sm" onClick={() => abort.current?.abort()}><Square size={13} aria-hidden /> Stop</button>
        ) : (
          <button className="btn btn-primary btn-sm" onClick={write} disabled={total === 0} data-write-plan>
            <Sparkles size={14} aria-hidden /> {content ? "Write again" : "Suggest a plan"}
          </button>
        )}
        {content && !streaming && !editing && <button className="btn btn-sm" onClick={() => setEditing(true)}>Edit</button>}
      </div>
      {total === 0 && <p className="muted small">Add tasks for this {agenda.period} first; the plan uses only your own tasks.</p>}
      {error && <ErrorMessage message={error} />}
      {editing ? (
        <>
          <textarea className="textarea mono" rows={14} value={content} onChange={(e) => setContent(e.target.value)} />
          <div className="row-actions">
            <button className="btn btn-primary btn-sm" onClick={save}>Save plan</button>
            <button className="btn btn-sm" onClick={() => { setEditing(false); setContent(agenda.plan?.content ?? ""); }}>Cancel</button>
          </div>
        </>
      ) : content ? (
        <div className="markdown plan-text" data-plan-text><Markdown text={content} /></div>
      ) : null}
      {(content || streaming) && (
        <p className="muted small">Written by the local model from your task list only{agenda.plan?.model ? ` (${agenda.plan.model})` : ""}. It doesn't change your tasks.</p>
      )}
    </Card>
  );
}
