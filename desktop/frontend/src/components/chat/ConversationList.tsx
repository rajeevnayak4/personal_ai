import { Plus, Search } from "lucide-react";
import { Fragment } from "react";
import { NavLink } from "react-router-dom";
import { relativeTime } from "../../services/format";
import type { ConversationSummary } from "../../services/types";
import { ErrorMessage, Spinner } from "../ui";

/** Renders a search snippet; \u0002 … \u0003 mark the matched words. */
function Snippet({ text }: { text: string }) {
  const parts = text.split(/(\u0002[^\u0003]*\u0003)/);
  return (
    <span className="conv-snippet">
      {parts.map((p, i) => p.startsWith("\u0002")
        ? <mark key={i}>{p.slice(1, -1)}</mark>
        : <Fragment key={i}>{p}</Fragment>)}
    </span>
  );
}

export function ConversationList({ items, loading, error, query, onQuery, onNew, streaming, onRetry }: {
  items: ConversationSummary[] | null;
  loading: boolean;
  error: string | null;
  query: string;
  onQuery: (q: string) => void;
  onNew: () => void;
  streaming: Set<number>;
  onRetry: () => void;
}) {
  return (
    <aside className="conv-panel" aria-label="Conversations">
      <div className="conv-panel-top">
        <button className="btn btn-primary new-chat" onClick={onNew} title="New conversation (⌘N)">
          <Plus size={15} aria-hidden /> New chat
        </button>
        <label className="search-box">
          <Search size={14} aria-hidden />
          <input value={query} onChange={(e) => onQuery(e.target.value)} placeholder="Search conversations"
            aria-label="Search conversations" />
        </label>
      </div>
      <div className="conv-list">
        {error && <ErrorMessage message={error} onRetry={onRetry} />}
        {loading && !items && <Spinner />}
        {items && items.length === 0 && (
          <p className="empty-state conv-empty">{query ? "No matching conversations." : "No conversations yet."}</p>
        )}
        {items?.map((c) => (
          <NavLink key={c.id} to={`/chat/${c.id}`} className={({ isActive }) => `conv-item${isActive ? " active" : ""}`}>
            <span className="conv-title">
              {streaming.has(c.id) && <span className="live-dot" title="Generating" aria-label="Generating" />}
              {c.title}
            </span>
            {c.snippet ? <Snippet text={c.snippet} /> : <span className="conv-time">{relativeTime(c.updated_at)}</span>}
          </NavLink>
        ))}
      </div>
    </aside>
  );
}
