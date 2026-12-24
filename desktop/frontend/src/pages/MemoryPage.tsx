import {
  Brain, Check, ChevronDown, ChevronRight, Download, History, Lock, Pencil, Plus, RotateCcw, Search,
  Settings2, Trash2, Upload, X,
} from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { Card, EmptyState, ErrorMessage, PageHeader, Spinner } from "../components/ui";
import { useApp } from "../context/AppContext";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { formatDateTime, relativeTime } from "../services/format";
import type { Memory, MemoryCategory, MemoryDetail, MemoryStatus } from "../services/types";

type Tab = "review" | MemoryCategory | "history" | "all";

const TABS: { id: Tab; label: string }[] = [
  { id: "review", label: "Review" },
  { id: "personal", label: "Personal" },
  { id: "conversational", label: "Conversational" },
  { id: "knowledge", label: "Knowledge" },
  { id: "history", label: "History" },
  { id: "all", label: "All" },
];

const CATEGORY_HELP: Record<MemoryCategory, string> = {
  personal: "About you: background, education, work, skills, goals, preferences.",
  conversational: "From your chats: decisions, plans, tasks, dates, projects, instructions.",
  knowledge: "Facts and notes you want the assistant to know. Documents join in Phase 4.",
};

function filterFor(tab: Tab): { category?: MemoryCategory; status?: MemoryStatus } {
  if (tab === "review") return { status: "unconfirmed" };
  if (tab === "history") return { status: "outdated" };
  if (tab === "all") return {};
  return { category: tab };
}

function useRun() {
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    }
  };
  return { error, setError, run };
}

function SourceLabel({ m }: { m: Memory }) {
  if (m.source === "user") return <span>Added by you</span>;
  if (m.source.startsWith("import")) return <span>Imported</span>;
  if (m.source.endsWith("(edited)")) return <span>Learned, edited by you</span>;
  if (m.source_conversation_id) return <Link to={`/chat/${m.source_conversation_id}`}>Learned from a conversation</Link>;
  if (m.source.startsWith("conversation:")) return <span>Learned from a deleted conversation</span>;
  return <span>{m.source}</span>;
}

function MemoryForm({ topics, initial, onSubmit, onCancel, submitLabel }: {
  topics: string[];
  initial?: Partial<Memory>;
  onSubmit: (v: { content: string; category: MemoryCategory; topic: string | null; is_sensitive: boolean;
    event_date: string | null }) => Promise<boolean>;
  onCancel: () => void;
  submitLabel: string;
}) {
  const [content, setContent] = useState(initial?.content ?? "");
  const [category, setCategory] = useState<MemoryCategory>(initial?.category ?? "personal");
  const [topic, setTopic] = useState(initial?.topic ?? "note");
  const [sensitive, setSensitive] = useState(initial?.is_sensitive ?? false);
  const [date, setDate] = useState(initial?.event_date ?? "");
  const [saving, setSaving] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    const ok = await onSubmit({ content: content.trim(), category, topic, is_sensitive: sensitive, event_date: date || null });
    setSaving(false);
    if (ok && !initial) setContent("");
  };
  return (
    <form className="memory-form" onSubmit={submit}>
      <textarea className="textarea" rows={2} autoFocus value={content} maxLength={1000}
        onChange={(e) => setContent(e.target.value)} aria-label="Memory"
        placeholder="e.g. “I'm studying for a Master of Data Science and graduate in June 2027.”" />
      <div className="memory-form-row">
        <select value={category} onChange={(e) => setCategory(e.target.value as MemoryCategory)} aria-label="Category">
          <option value="personal">Personal</option>
          <option value="conversational">Conversational</option>
          <option value="knowledge">Knowledge</option>
        </select>
        <select value={topic ?? "note"} onChange={(e) => setTopic(e.target.value)} aria-label="Topic">
          {topics.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        <input type="date" value={date} onChange={(e) => setDate(e.target.value)} aria-label="Date (optional)" />
        <label className="check small"><input type="checkbox" checked={sensitive} onChange={(e) => setSensitive(e.target.checked)} /> Sensitive</label>
        <span className="push-right" />
        <button type="button" className="btn btn-sm btn-ghost" onClick={onCancel}>Cancel</button>
        <button type="submit" className="btn btn-sm btn-primary" disabled={saving || content.trim().length < 3}>
          {saving ? "Saving…" : submitLabel}
        </button>
      </div>
      <p className="muted small">{CATEGORY_HELP[category]}</p>
    </form>
  );
}

function Details({ id }: { id: number }) {
  const { data, error } = useApi<MemoryDetail>(() => api.memory(id), [id]);
  if (error) return <ErrorMessage message={error} />;
  if (!data) return <Spinner />;
  const related = data.related.filter((r) => r.relation === "related");
  return (
    <div className="memory-details">
      <dl className="facts">
        <dt>Recorded</dt><dd>{formatDateTime(data.created_at)}</dd>
        <dt>Last changed</dt><dd>{formatDateTime(data.updated_at)}</dd>
        <dt>Used in answers</dt><dd>{data.use_count} time{data.use_count === 1 ? "" : "s"}
          {data.last_used_at ? `, last ${relativeTime(data.last_used_at)}` : ""}</dd>
      </dl>
      {data.history.length > 0 && (
        <>
          <h4><History size={13} aria-hidden /> Earlier versions</h4>
          <ul>{data.history.map((h) => <li key={h.id} className="muted">{h.content} <span className="small">({formatDateTime(h.updated_at)})</span></li>)}</ul>
        </>
      )}
      {data.replaced_by.length > 0 && (
        <>
          <h4>Replaced by</h4>
          <ul>{data.replaced_by.map((h) => <li key={h.id}>{h.content} <span className="muted small">({h.status})</span></li>)}</ul>
        </>
      )}
      {related.length > 0 && (
        <>
          <h4>Related memories</h4>
          <ul>{related.map((r) => <li key={r.id}>{r.content}</li>)}</ul>
        </>
      )}
    </div>
  );
}

function MemoryItem({ m, topics, onChange }: { m: Memory; topics: string[]; onChange: () => void }) {
  const [editing, setEditing] = useState(false);
  const [open, setOpen] = useState(false);
  const { error, run } = useRun();
  const act = (fn: () => Promise<unknown>) => run(async () => { await fn(); onChange(); });

  return (
    <li className={`memory-item status-${m.status}`} data-memory-id={m.id}>
      {editing ? (
        <MemoryForm topics={topics} initial={m} submitLabel="Save" onCancel={() => setEditing(false)}
          onSubmit={(v) => run(async () => { await api.editMemory(m.id, v); setEditing(false); onChange(); })} />
      ) : (
        <>
          <div className="memory-main">
            <button className="icon-btn" aria-label={open ? "Hide details" : "Show details"} onClick={() => setOpen(!open)}>
              {open ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
            </button>
            <div className="memory-text">
              <p>{m.is_sensitive && <Lock size={13} aria-label="Sensitive" className="sensitive-icon" />} {m.content}</p>
              {m.supersedes_content && m.status === "unconfirmed" && (
                <p className="memory-replaces">Would replace: <s>{m.supersedes_content}</s></p>
              )}
              <div className="memory-meta">
                <span className={`badge status-badge-${m.status}`}>
                  {m.status === "unconfirmed" ? "Needs review" : m.status === "outdated" ? "Outdated" : "Confirmed"}
                </span>
                <span className="badge">{m.category}</span>
                {m.topic && <span className="badge">{m.topic}</span>}
                {m.event_date && <span className="badge">{m.event_date}</span>}
                {m.status === "unconfirmed" && <span className="badge">confidence {Math.round(m.confidence * 100)}%</span>}
                {m.score != null && <span className="badge">match {Math.round(m.score * 100)}%</span>}
                <span className="muted small"><SourceLabel m={m} /> · {relativeTime(m.updated_at)}</span>
              </div>
            </div>
            <div className="memory-actions">
              {m.status === "unconfirmed" && (
                <button className="btn btn-sm btn-primary" onClick={() => act(() => api.confirmMemory(m.id))}>
                  <Check size={14} aria-hidden /> Confirm
                </button>
              )}
              <button className="icon-btn" title="Edit" aria-label="Edit memory" onClick={() => setEditing(true)}>
                <Pencil size={14} aria-hidden />
              </button>
              {m.status === "outdated" ? (
                <button className="icon-btn" title="Restore as current" aria-label="Restore memory" onClick={() => act(() => api.restoreMemory(m.id))}>
                  <RotateCcw size={14} aria-hidden />
                </button>
              ) : m.status === "confirmed" ? (
                <button className="icon-btn" title="Mark as outdated (kept as history)" aria-label="Mark as outdated"
                  onClick={() => act(() => api.outdateMemory(m.id))}>
                  <History size={14} aria-hidden />
                </button>
              ) : null}
              <button className="icon-btn danger" title={m.status === "unconfirmed" ? "Reject" : "Delete"}
                aria-label={m.status === "unconfirmed" ? "Reject memory" : "Delete memory"}
                onClick={() => {
                  if (m.status !== "unconfirmed" && !window.confirm(`Delete this memory permanently?\n\n“${m.content}”`)) return;
                  act(() => api.deleteMemory(m.id));
                }}>
                {m.status === "unconfirmed" ? <X size={15} aria-hidden /> : <Trash2 size={14} aria-hidden />}
              </button>
            </div>
          </div>
          {open && <Details id={m.id} />}
        </>
      )}
      {error && <ErrorMessage message={error} />}
    </li>
  );
}

function MemorySettings({ onChange }: { onChange: () => void }) {
  const { settings, updateSettings } = useApp();
  const stats = useApi(() => api.memoryStats(), [], 5_000);
  const { error, run } = useRun();
  const [importResult, setImportResult] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const idx = stats.data?.index;
  const worker = stats.data?.worker;

  const exportAll = () => run(async () => {
    const data = await api.exportMemories();
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `memories-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  const importFile = async (file: File | undefined) => {
    if (!file) return;
    setImportResult(null);
    await run(async () => {
      let data: unknown;
      try {
        data = JSON.parse(await file.text());
      } catch {
        throw new Error("That file is not valid JSON.");
      }
      const r = await api.importMemories(data);
      setImportResult(`Imported ${r.imported}, skipped ${r.duplicates} duplicate${r.duplicates === 1 ? "" : "s"}` +
        (r.skipped ? ` and ${r.skipped} invalid` : "") + ".");
      onChange();
    });
  };

  return (
    <Card title="Memory settings" icon={<Settings2 size={16} aria-hidden />}>
      <div className="stack-tight">
        <label className="check">
          <input type="checkbox" checked={settings.memory_enabled}
            onChange={(e) => run(() => updateSettings({ memory_enabled: e.target.checked }))} />
          Use memories when answering
        </label>
        <label className="check">
          <input type="checkbox" checked={settings.memory_auto_extract}
            onChange={(e) => run(() => updateSettings({ memory_auto_extract: e.target.checked }))} />
          Learn from conversations (new memories wait for your review)
        </label>
      </div>
      <dl className="facts top-gap">
        <dt>Search model</dt>
        <dd>
          {idx?.configured_model ?? "none"} ·{" "}
          {idx ? (idx.model_installed ? `${idx.indexed} of ${idx.total} memories indexed` : "not installed (keyword search only)") : "…"}
        </dd>
        <dt>Background work</dt>
        <dd>{worker?.running ? (worker.running.kind === "learn" ? "Learning from a conversation…" : "Indexing…")
          : worker?.queued ? `${worker.queued} queued (waits until chat is idle)` : "Idle"}</dd>
      </dl>
      <div className="row-actions">
        {idx && !idx.model_installed && idx.configured_model && (
          <button className="btn btn-sm btn-primary" onClick={() => run(() => api.pullModel(idx.configured_model!))}>
            <Download size={14} aria-hidden /> Download {idx.configured_model}
          </button>
        )}
        {idx?.model_installed && idx.indexed < idx.total && (
          <button className="btn btn-sm" onClick={() => run(() => api.reindexMemories())}>Index now</button>
        )}
        <button className="btn btn-sm" onClick={exportAll}><Download size={14} aria-hidden /> Export</button>
        <button className="btn btn-sm" onClick={() => fileRef.current?.click()}><Upload size={14} aria-hidden /> Import</button>
        <input ref={fileRef} type="file" accept="application/json,.json" hidden
          onChange={(e) => { importFile(e.target.files?.[0]); e.target.value = ""; }} />
        {importResult && <span className="small text-ok">{importResult}</span>}
      </div>
      <p className="muted small">Exports contain every memory in plain text. Keep the file somewhere private.</p>
      {error && <ErrorMessage message={error} />}
    </Card>
  );
}

export function MemoryPage() {
  const [tab, setTab] = useState<Tab>("review");
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const [adding, setAdding] = useState(false);
  const { error, setError, run } = useRun();

  useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 300);
    return () => clearTimeout(t);
  }, [query]);

  const stats = useApi(() => api.memoryStats(), [], 10_000);
  const topics = useApi(() => api.memoryTopics());
  const list = useApi(() => api.memories({ ...filterFor(tab), q: debounced || undefined }), [tab, debounced], 15_000);
  const refresh = () => {
    list.reload();
    stats.reload();
  };

  // Open on Review only when there is something to review.
  const initialised = useRef(false);
  useEffect(() => {
    if (stats.data && !initialised.current) {
      initialised.current = true;
      if (stats.data.by_status.unconfirmed === 0) setTab("personal");
    }
  }, [stats.data]);

  const counts: Partial<Record<Tab, number>> = stats.data ? {
    review: stats.data.by_status.unconfirmed,
    personal: stats.data.by_category.personal,
    conversational: stats.data.by_category.conversational,
    knowledge: stats.data.by_category.knowledge,
    history: stats.data.by_status.outdated,
    all: stats.data.total,
  } : {};

  return (
    <div className="page" data-page="memory">
      <PageHeader title="Memory Centre" subtitle="What your assistant remembers about you. Everything here stays on this Mac.">
        <button className="btn btn-primary" onClick={() => { setAdding(true); setError(null); }}>
          <Plus size={15} aria-hidden /> Add memory
        </button>
      </PageHeader>

      <div className="stack wide">
        {adding && topics.data && (
          <Card title="New memory" icon={<Brain size={16} aria-hidden />}>
            <MemoryForm topics={topics.data.topics} submitLabel="Save memory" onCancel={() => setAdding(false)}
              onSubmit={(v) => run(async () => { await api.addMemory(v); setAdding(false); refresh(); })} />
            {error && <ErrorMessage message={error} />}
          </Card>
        )}

        <Card>
          <div className="memory-toolbar">
            <div className="tabs" role="tablist">
              {TABS.map((t) => (
                <button key={t.id} role="tab" aria-selected={tab === t.id} className={tab === t.id ? "selected" : ""}
                  onClick={() => setTab(t.id)}>
                  {t.label}{counts[t.id] ? <span className="tab-count">{counts[t.id]}</span> : null}
                </button>
              ))}
            </div>
            <label className="search-box memory-search">
              <Search size={14} aria-hidden />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search by meaning or words"
                aria-label="Search memories" />
            </label>
          </div>
          {tab === "review" && (
            <p className="muted small review-help">
              Learned automatically from your conversations. Nothing here is treated as fact until you confirm it.
              Unconfirmed memories may be used, but always flagged as uncertain; sensitive ones aren't used at all.
            </p>
          )}
          {list.error && <ErrorMessage message={list.error} onRetry={list.reload} />}
          {list.loading && !list.data && <Spinner />}
          {list.data && list.data.length === 0 && (
            <EmptyState>
              {debounced ? "No matching memories." : tab === "review" ? "Nothing to review."
                : tab === "history" ? "No outdated memories." : "No memories here yet. Chat with your assistant or add one yourself."}
            </EmptyState>
          )}
          {list.data && list.data.length > 0 && topics.data && (
            <ul className="memory-list">
              {list.data.map((m) => <MemoryItem key={m.id} m={m} topics={topics.data!.topics} onChange={refresh} />)}
            </ul>
          )}
        </Card>

        <MemorySettings onChange={refresh} />
      </div>
    </div>
  );
}
