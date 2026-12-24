import { ArrowRight, Bell, Bot, Brain, Clock, FileText, ListChecks, MessageSquare, Sparkles } from "lucide-react";
import { Link } from "react-router-dom";
import { SystemStatusCard } from "../components/SystemStatusCard";
import { Card, EmptyState, ErrorMessage, PageHeader, Spinner } from "../components/ui";
import { useApp } from "../context/AppContext";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { describeActivity, dueLabel, formatDateTime, greeting, isoDay, relativeTime } from "../services/format";

export function DashboardPage() {
  const { profile } = useApp();
  const { data, error, loading, reload } = useApi(() => api.dashboard(), [], 30_000);
  const name = profile?.display_name.split(" ")[0];

  return (
    <div className="page" data-page="dashboard">
      <PageHeader
        title={`${greeting()}${name ? `, ${name}` : ""}`}
        subtitle={new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" })}
      />

      <Link to="/chat" className="chat-shortcut">
        <MessageSquare size={18} aria-hidden />
        <span>Start a conversation with your assistant</span>
        <ArrowRight size={16} aria-hidden className="push-right" />
      </Link>

      {error && <ErrorMessage message={error} onRetry={reload} />}
      {loading && !data && <Spinner />}

      {data && (
        <div className="grid">
          <Card title="Recent conversations" icon={<MessageSquare size={16} aria-hidden />}>
            {data.recent_conversations.length === 0 ? (
              <EmptyState>No conversations yet.</EmptyState>
            ) : (
              <ul className="list">
                {data.recent_conversations.map((c) => (
                  <li key={c.id}>
                    <Link to={`/chat/${c.id}`} className="list-link">{c.title}</Link>
                    <span className="muted">{relativeTime(c.updated_at)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card title="Memory" icon={<Brain size={16} aria-hidden />}
            action={<Link to="/memory" className="btn btn-sm">Open</Link>}>
            <p className="memory-summary">
              <strong>{data.memories.total}</strong> thing{data.memories.total === 1 ? "" : "s"} remembered
              {data.memories.awaiting_review > 0 && (
                <> · <Link to="/memory" className="list-link"><strong>{data.memories.awaiting_review}</strong> awaiting your review</Link></>
              )}
            </p>
            <p className="muted small">Learned from your chats and checked by you. Nothing leaves this Mac.</p>
          </Card>

          <Card title="Pending tasks" icon={<ListChecks size={16} aria-hidden />}
            action={<Link to="/tasks" className="btn btn-sm">Open</Link>}>
            {data.pending_tasks.length === 0 ? (
              <EmptyState>Nothing pending. <Link to="/tasks" className="list-link">Add a task</Link>.</EmptyState>
            ) : (
              <ul className="list">
                {data.pending_tasks.map((t) => (
                  <li key={t.id}>
                    <Link to="/tasks" className="list-link">{t.title}</Link>
                    <span className={`muted${t.due_date && t.due_date < isoDay(new Date()) ? " text-error" : ""}`}>
                      {t.due_date ? dueLabel({ due_date: t.due_date, due_time: t.due_at ? new Date(t.due_at).toTimeString().slice(0, 5) : null })
                        : t.priority !== "none" ? `${t.priority} priority` : ""}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card title="Upcoming reminders" icon={<Bell size={16} aria-hidden />}
            action={<Link to="/projects" className="btn btn-sm">Projects</Link>}>
            {data.upcoming_reminders.length === 0 ? (
              <EmptyState>No upcoming reminders.</EmptyState>
            ) : (
              <ul className="list">
                {data.upcoming_reminders.map((r) => (
                  <li key={r.id}><span>{r.title}</span><span className="muted">{formatDateTime(r.remind_at)}</span></li>
                ))}
              </ul>
            )}
          </Card>

          <Card title="Recent documents" icon={<FileText size={16} aria-hidden />}>
            {data.recent_documents.length === 0 ? (
              <EmptyState>No documents yet. <Link to="/knowledge" className="list-link">Import some</Link>.</EmptyState>
            ) : (
              <ul className="list">
                {data.recent_documents.map((d) => (
                  <li key={d.id}>
                    <Link to={`/knowledge/${d.id}`} className="list-link">{d.title}</Link>
                    <span className="muted">{d.status === "indexed" ? relativeTime(d.created_at) : d.status}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card title="Agent activity" icon={<Bot size={16} aria-hidden />}>
            {data.recent_agent_activity.length === 0 ? (
              <EmptyState>No agent runs yet.</EmptyState>
            ) : (
              <ul className="list">
                {data.recent_agent_activity.map((a) => (
                  <li key={a.id}><span>{a.instruction}</span><span className="muted">{a.status}</span></li>
                ))}
              </ul>
            )}
          </Card>

          <SystemStatusCard />

          <Card title="Recent activity" icon={<Clock size={16} aria-hidden />} className="span-2">
            {data.recent_activity.length === 0 ? (
              <EmptyState>No activity recorded.</EmptyState>
            ) : (
              <ul className="list">
                {data.recent_activity.map((a) => (
                  <li key={a.id}>
                    <span className={a.level === "error" ? "text-error" : ""}>
                      <Sparkles size={13} aria-hidden className="muted" /> {describeActivity(a.category, a.action)}
                    </span>
                    <span className="muted">{relativeTime(a.timestamp)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
    </div>
  );
}
