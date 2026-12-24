import { Bell, BookOpen, Brain, Check, FileText, ListChecks, RefreshCw, Repeat, TriangleAlert } from "lucide-react";
import { Link } from "react-router-dom";
import { useEffect, useState } from "react";
import { api } from "../../services/api";
import { dueLabel, formatBytes, formatDateTime } from "../../services/format";
import type { Attachment, Message, SuggestedTask } from "../../services/types";
import { CopyButton, Markdown } from "./Markdown";

function ImageAttachment({ convId, att }: { convId: number; att: Attachment }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let revoked = false;
    let objectUrl: string | null = null;
    api.attachmentBlob(convId, att.id).then((b) => {
      if (revoked) return;
      objectUrl = URL.createObjectURL(b);
      setUrl(objectUrl);
    }).catch(() => setUrl(null));
    return () => {
      revoked = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [convId, att.id]);
  return url ? <img className="att-image" src={url} alt={att.name} /> : <span className="att-chip">{att.name}</span>;
}

function Attachments({ convId, items }: { convId: number; items: Attachment[] }) {
  return (
    <div className="attachments">
      {items.map((a) => a.kind === "image"
        ? <ImageAttachment key={a.id} convId={convId} att={a} />
        : <span key={a.id} className="att-chip"><FileText size={13} aria-hidden /> {a.name} · {formatBytes(a.size)}</span>)}
    </div>
  );
}

/** A task the assistant offered to create. Nothing is saved until the user presses Create. */
function TaskSuggestion({ convId, messageId, initial }: { convId: number; messageId: number; initial: SuggestedTask }) {
  const [s, setS] = useState(initial);
  const [title, setTitle] = useState(initial.task.title);
  const [remind, setRemind] = useState(initial.reminders.length > 0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const act = async (state: "created" | "dismissed") => {
    setBusy(true);
    setError(null);
    try {
      let taskId: number | undefined;
      if (state === "created") {
        const t = await api.createTask({
          ...s.task, title: title.trim(), reminders: remind ? s.reminders : [],
          new_project: s.project?.new ? s.project.name : null, source: "chat",
        });
        taskId = t.id;
      }
      const r = await api.resolveSuggestion(convId, messageId, state, taskId);
      setS(r.suggested_task);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  if (s.state === "dismissed") return null;
  const when = dueLabel(s.task);
  return (
    <div className="task-suggestion" data-task-suggestion={s.state}>
      <div className="task-suggestion-head">
        <ListChecks size={14} aria-hidden />
        {s.state === "created" ? (
          <span><Check size={13} aria-hidden /> Added to <Link to="/tasks">your tasks</Link>: <strong>{s.task.title}</strong></span>
        ) : <span>{s.intent === "reminder" ? "Set this reminder?" : "Add this task?"}</span>}
      </div>
      {s.state === "offered" && (
        <>
          <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Task title" maxLength={300} />
          <div className="chips">
            <span className="chip">{when ?? "No date"}</span>
            {s.recurrence_text && <span className="chip"><Repeat size={12} aria-hidden /> {s.recurrence_text}</span>}
            {s.project && <span className="chip">#{s.project.name}{s.project.new ? " (new)" : ""}</span>}
            {s.task.priority !== "none" && <span className="chip">{s.task.priority} priority</span>}
            {s.reminders.length > 0 && (
              <label className="chip"><input type="checkbox" checked={remind} onChange={(e) => setRemind(e.target.checked)} />
                <Bell size={12} aria-hidden /> remind me</label>
            )}
          </div>
          {s.warnings.map((w) => <p key={w} className="small text-warn"><TriangleAlert size={12} aria-hidden /> {w}</p>)}
          {error && <p className="small text-error">{error}</p>}
          <div className="row-actions">
            <button className="btn btn-primary btn-sm" onClick={() => act("created")} disabled={busy || !title.trim()} data-create-task>Create</button>
            <button className="btn btn-ghost btn-sm" onClick={() => act("dismissed")} disabled={busy}>No thanks</button>
            <Link to="/tasks" className="small push-right">Open Tasks</Link>
          </div>
        </>
      )}
    </div>
  );
}

function Thinking({ text, open }: { text: string; open?: boolean }) {
  return (
    <details className="thinking" open={open}>
      <summary><Brain size={13} aria-hidden /> Reasoning</summary>
      <p>{text}</p>
    </details>
  );
}

export function MessageView({ message, convId, canRegenerate, onRegenerate }: {
  message: Message;
  convId: number;
  canRegenerate: boolean;
  onRegenerate: () => void;
}) {
  const m = message.metadata ?? {};
  if (message.role === "user") {
    return (
      <div className="msg msg-user" data-role="user">
        <div className="bubble">
          {m.attachments?.length ? <Attachments convId={convId} items={m.attachments} /> : null}
          {message.content && <div className="user-text">{message.content}</div>}
        </div>
      </div>
    );
  }
  return (
    <div className="msg msg-assistant" data-role="assistant">
      {m.thinking && <Thinking text={m.thinking} />}
      <Markdown text={message.content || (m.stopped ? "" : "_(empty reply)_")} />
      {(m.stopped || m.interrupted) && (
        <p className="msg-note">{m.stopped ? "Stopped." : `Interrupted${m.error ? `: ${m.error}` : "."}`}</p>
      )}
      {m.sources && m.sources.length > 0 && (() => {
        // Older replies have no "cited" flag: treat every source as cited.
        const anyFlag = m.sources.some((s) => s.cited !== undefined);
        const cited = m.sources.filter((s) => !anyFlag || s.cited);
        const other = m.sources.filter((s) => anyFlag && !s.cited);
        const link = (s: (typeof m.sources)[number]) => (
          <Link to={`/knowledge/${s.document_id}?chunk=${s.chunk_id}`} title={s.excerpt}>
            {s.title}{s.location ? `, ${s.location}` : ""}
          </Link>
        );
        return (
          <div className="sources" aria-label="Sources">
            {cited.length > 0 && (
              <>
                <span className="sources-label"><BookOpen size={12} aria-hidden /> Sources</span>
                <ol>{cited.map((s) => <li key={s.n} value={s.n}>{link(s)}</li>)}</ol>
              </>
            )}
            {other.length > 0 && (
              <p className="sources-other">
                {cited.length ? "Also read" : <><BookOpen size={12} aria-hidden /> Read, but not cited</>}:{" "}
                {other.map((s, i) => <span key={s.n}>{i > 0 && " · "}[{s.n}] {link(s)}</span>)}
              </p>
            )}
          </div>
        );
      })()}
      {m.suggested_task && <TaskSuggestion convId={convId} messageId={message.id} initial={m.suggested_task} />}
      {m.memories_used && m.memories_used.length > 0 && (
        <details className="memories-used">
          <summary><Brain size={12} aria-hidden /> Used {m.memories_used.length} memor{m.memories_used.length === 1 ? "y" : "ies"}</summary>
          <ul>
            {m.memories_used.map((u) => (
              <li key={u.id}>{u.content}{u.status !== "confirmed" && <span className="muted"> (unconfirmed)</span>}</li>
            ))}
          </ul>
          <Link to="/memory" className="small">Review in Memory Centre</Link>
        </details>
      )}
      <div className="msg-actions">
        <CopyButton text={message.content} label="Copy response" />
        {canRegenerate && (
          <button className="icon-btn" title="Regenerate response" aria-label="Regenerate response" onClick={onRegenerate}>
            <RefreshCw size={14} aria-hidden />
          </button>
        )}
        <span className="msg-meta" title={formatDateTime(message.created_at)}>
          {message.model}{m.tokens_per_second ? ` · ${m.tokens_per_second} tok/s` : ""}
        </span>
      </div>
    </div>
  );
}

export function StreamingMessage({ content, thinking, model }: { content: string; thinking: string; model: string | null }) {
  return (
    <div className="msg msg-assistant streaming" data-role="assistant" data-streaming>
      {thinking && <Thinking text={thinking} open={!content} />}
      {content ? <Markdown text={content} /> : (
        <p className="muted typing">{model ? `${model} is thinking` : "Starting"}<span className="dots" aria-hidden /></p>
      )}
    </div>
  );
}
