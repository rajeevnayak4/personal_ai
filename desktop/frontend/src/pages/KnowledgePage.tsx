import {
  ArrowLeft, CircleX, Copy, Download, FileSpreadsheet, FileText, FileCode, Library as LibraryIcon, MessageSquare, RefreshCw,
  Search, Settings2, Trash2, Upload,
} from "lucide-react";
import { useEffect, useRef, useState, type DragEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Card, EmptyState, ErrorMessage, PageHeader, Spinner } from "../components/ui";
import { useApp } from "../context/AppContext";
import { useApi } from "../hooks/useApi";
import { api, DuplicateError } from "../services/api";
import { formatBytes, formatDateTime, relativeTime } from "../services/format";
import type { DocCategory, KnowledgeDocument, SearchHit } from "../services/types";

export const DOC_CATEGORIES: DocCategory[] =
  ["personal", "work", "study", "finance", "health", "legal", "technical", "reference", "other"];
const ACCEPT = ".pdf,.docx,.xlsx,.xlsm,.csv,.tsv,.txt,.md,.markdown,.log,.json,.yaml,.yml,.toml,.xml,.html,.css," +
  ".py,.js,.jsx,.ts,.tsx,.java,.kt,.c,.h,.cpp,.hpp,.cs,.go,.rs,.rb,.php,.swift,.sql,.sh,.r,.scala,.lua,.ini,.cfg";
const TYPE_LABEL: Record<string, string> = {
  pdf: "PDF", docx: "Word", xlsx: "Excel", csv: "CSV", text: "Text", markdown: "Markdown", code: "Code",
};

export function DocIcon({ type, size = 16 }: { type: string | null; size?: number }) {
  if (type === "xlsx" || type === "csv") return <FileSpreadsheet size={size} aria-hidden />;
  if (type === "code") return <FileCode size={size} aria-hidden />;
  return <FileText size={size} aria-hidden />;
}

function statusText(d: KnowledgeDocument): string {
  if (d.status === "pending") return "Waiting to be read…";
  if (d.status === "indexing") return "Reading…";
  if (d.status === "failed") return "Couldn't be read";
  if (d.chunk_count && d.embedded_chunks < d.chunk_count) {
    return `Indexing for meaning ${Math.round((100 * d.embedded_chunks) / d.chunk_count)}%`;
  }
  return "Ready";
}

function busy(d: KnowledgeDocument, modelInstalled: boolean) {
  return d.status === "pending" || d.status === "indexing" ||
    (modelInstalled && d.status === "indexed" && d.embedded_chunks < d.chunk_count);
}

type UploadNote = { name: string; kind: "ok" | "error" | "duplicate"; text: string; docId?: number };

function Importer({ onImported }: { onImported: () => void }) {
  const [notes, setNotes] = useState<UploadNote[]>([]);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  const upload = async (files: File[]) => {
    if (!files.length) return;
    setNotes([]);
    setUploading(files.length);
    for (const file of files) {
      try {
        const doc = await api.importDocument(file);
        setNotes((n) => [...n, { name: file.name, kind: "ok", text: "Imported", docId: doc.id }]);
      } catch (e) {
        if (e instanceof DuplicateError) {
          setNotes((n) => [...n, { name: file.name, kind: "duplicate", text: "Already in your library",
            docId: e.existing.id }]);
        } else {
          setNotes((n) => [...n, { name: file.name, kind: "error", text: e instanceof Error ? e.message : String(e) }]);
        }
      } finally {
        setUploading((u) => u - 1);
        onImported();
      }
    }
  };

  const drop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    upload(Array.from(e.dataTransfer.files));
  };

  return (
    <div>
      <div className={`dropzone${dragging ? " dragging" : ""}`} onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)} onDrop={drop}>
        <Upload size={20} aria-hidden />
        <div>
          <strong>Drop files here</strong> or{" "}
          <button className="link-btn" onClick={() => input.current?.click()}>choose files</button>
          <p className="muted small">PDF, Word, Excel, CSV, text, Markdown and code · up to 50 MB each ·
            copied into your private data folder</p>
        </div>
        <input ref={input} type="file" multiple hidden accept={ACCEPT} aria-label="Import files"
          onChange={(e) => { upload(Array.from(e.target.files ?? [])); e.target.value = ""; }} />
      </div>
      {uploading > 0 && <Spinner label={`Importing ${uploading} file${uploading === 1 ? "" : "s"}…`} />}
      {notes.length > 0 && (
        <ul className="upload-notes">
          {notes.map((n, i) => (
            <li key={i} className={`note-${n.kind}`}>
              <strong>{n.name}</strong>: {n.text}
              {n.docId && <> · <Link to={`/knowledge/${n.docId}`}>open</Link></>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Results({ hits }: { hits: SearchHit[] }) {
  if (!hits.length) return <EmptyState>No passages match. Try other words, or a question.</EmptyState>;
  return (
    <ul className="search-hits">
      {hits.map((h) => (
        <li key={h.id}>
          <Link to={`/knowledge/${h.document_id}?chunk=${h.id}`} className="hit-title">
            <DocIcon type={h.file_type} size={14} /> {h.title}
            {h.location && <span className="muted"> · {h.location}</span>}
          </Link>
          <p className="hit-text">{h.content.length > 420 ? `${h.content.slice(0, 420)}…` : h.content}</p>
          <span className="badge">{h.match}{h.score != null ? ` ${Math.round(h.score * 100)}%` : ""}</span>
        </li>
      ))}
    </ul>
  );
}

function LibrarySettings({ onChange }: { onChange: () => void }) {
  const { settings, updateSettings } = useApp();
  const stats = useApi(() => api.knowledgeStats(), [], 5_000);
  const [error, setError] = useState<string | null>(null);
  const idx = stats.data?.index;
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      onChange();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  return (
    <Card title="Library settings" icon={<Settings2 size={16} aria-hidden />}>
      <label className="check">
        <input type="checkbox" checked={settings.knowledge_in_chat}
          onChange={(e) => run(() => updateSettings({ knowledge_in_chat: e.target.checked }))} />
        Search my documents when answering in chat (answers cite the passages they use)
      </label>
      <dl className="facts top-gap">
        <dt>Stored</dt>
        <dd>{stats.data ? `${stats.data.documents} documents · ${formatBytes(stats.data.bytes)} · ${stats.data.chunks} passages` : "…"}</dd>
        <dt>Search model</dt>
        <dd>{idx ? (idx.model_installed ? `${idx.configured_model} · ${idx.embedded} of ${idx.chunks} passages indexed`
          : `${idx.configured_model ?? "none"} not installed (keyword search only)`) : "…"}</dd>
      </dl>
      <div className="row-actions">
        {idx && !idx.model_installed && idx.configured_model && (
          <button className="btn btn-sm btn-primary" onClick={() => run(() => api.pullModel(idx.configured_model!))}>
            <Download size={14} aria-hidden /> Download {idx.configured_model}
          </button>
        )}
        {idx?.model_installed && idx.embedded < idx.chunks && (
          <button className="btn btn-sm" onClick={() => run(() => api.reindexKnowledge())}>Index now</button>
        )}
      </div>
      <p className="muted small">Indexing runs in the background at about 4 passages a second and pauses while
        the assistant is answering. Nothing is uploaded anywhere.</p>
      {error && <ErrorMessage message={error} />}
    </Card>
  );
}

function Library() {
  const [category, setCategory] = useState<DocCategory | "">("");
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 350);
    return () => clearTimeout(t);
  }, [query]);
  const stats = useApi(() => api.knowledgeStats(), [], 10_000);
  const modelInstalled = !!stats.data?.index.model_installed;
  const [fast, setFast] = useState(false);
  const docs = useApi(() => api.knowledgeDocuments(category || undefined), [category], fast ? 1_500 : 15_000);
  const search = useApi(() => (debounced ? api.searchKnowledge(debounced) : Promise.resolve(null)), [debounced]);
  useEffect(() => {
    setFast(!!docs.data?.some((d) => busy(d, modelInstalled)));
  }, [docs.data, modelInstalled]);
  const refresh = () => {
    docs.reload();
    stats.reload();
  };

  return (
    <div className="page" data-page="knowledge">
      <PageHeader title="Knowledge Base"
        subtitle="Your documents, read and indexed on this Mac. Ask about them in chat and answers cite the page." />
      <div className="stack wide">
        <Card><Importer onImported={refresh} /></Card>
        <Card>
          <div className="memory-toolbar">
            <label className="search-box memory-search kb-search">
              <Search size={14} aria-hidden />
              <input value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search documents"
                placeholder="Search inside your documents by meaning or words" />
            </label>
            {!debounced && (
              <select value={category} onChange={(e) => setCategory(e.target.value as DocCategory | "")}
                aria-label="Category">
                <option value="">All categories</option>
                {DOC_CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            )}
          </div>
          {debounced ? (
            search.loading && !search.data ? <Spinner label="Searching…" />
              : search.error ? <ErrorMessage message={search.error} />
              : search.data ? <Results hits={search.data} /> : null
          ) : (
            <>
              {docs.error && <ErrorMessage message={docs.error} onRetry={docs.reload} />}
              {docs.loading && !docs.data && <Spinner />}
              {docs.data && docs.data.length === 0 && (
                <EmptyState>{category ? "No documents in this category." : "Your library is empty. Import a document to begin."}</EmptyState>
              )}
              {docs.data && docs.data.length > 0 && (
                <ul className="doc-list">
                  {docs.data.map((d) => (
                    <li key={d.id} data-doc-status={d.status}>
                      <Link to={`/knowledge/${d.id}`} className="doc-row">
                        <span className="doc-icon"><DocIcon type={d.file_type} /></span>
                        <span className="doc-main">
                          <span className="doc-title">{d.title}</span>
                          <span className="muted small">
                            {TYPE_LABEL[d.file_type ?? ""] ?? d.file_type} · {formatBytes(d.size_bytes)}
                            {d.page_count ? ` · ${d.page_count} ${d.file_type === "xlsx" ? "sheet" : "page"}${d.page_count === 1 ? "" : "s"}` : ""}
                            {" · "}{relativeTime(d.created_at)}
                          </span>
                          {d.summary && <span className="doc-summary">{d.summary}</span>}
                        </span>
                        <span className="doc-side">
                          {d.category && <span className="badge">{d.category}</span>}
                          {d.near_duplicate_of && <span className="badge warn" title="Very similar to another document">
                            <Copy size={11} aria-hidden /> near-duplicate</span>}
                          <span className={`doc-status status-${d.status}`}>
                            {d.status === "failed" && <CircleX size={12} aria-hidden />} {statusText(d)}
                          </span>
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </Card>
        <LibrarySettings onChange={refresh} />
      </div>
    </div>
  );
}

function DocumentView({ id }: { id: number }) {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const focusChunk = Number(params.get("chunk")) || null;
  const [fast, setFast] = useState(false);
  const doc = useApi(() => api.knowledgeDocument(id), [id], fast ? 1_500 : undefined);
  const stats = useApi(() => api.knowledgeStats(), []);
  const chunks = useApi(() => api.knowledgeChunks(id), [id, doc.data?.status, doc.data?.chunk_count]);
  const [error, setError] = useState<string | null>(null);
  const [title, setTitle] = useState<string | null>(null);
  const [inDoc, setInDoc] = useState("");
  const [inDocQuery, setInDocQuery] = useState("");
  const found = useApi(() => (inDocQuery ? api.searchKnowledge(inDocQuery, [id]) : Promise.resolve(null)), [inDocQuery, id]);

  useEffect(() => {
    setFast(!!doc.data && busy(doc.data, !!stats.data?.index.model_installed));
  }, [doc.data, stats.data]);
  useEffect(() => {
    if (focusChunk && chunks.data) {
      document.getElementById(`chunk-${focusChunk}`)?.scrollIntoView?.({ block: "center" });
    }
  }, [focusChunk, chunks.data]);

  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      doc.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  if (doc.error) return <div className="page"><ErrorMessage message={doc.error} /></div>;
  if (!doc.data) return <div className="page"><Spinner /></div>;
  const d = doc.data;

  const ask = () => run(async () => {
    const conv = await api.createConversation([d.id]);
    navigate(`/chat/${conv.id}`);
  });
  const download = () => run(async () => {
    const blob = await api.documentFile(d.id);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = d.original_name ?? d.title;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  const remove = () => {
    if (!window.confirm(`Delete “${d.title}” from your library? The stored copy and its index are removed. ` +
      "Answers that cited it keep their quotes.")) return;
    run(async () => {
      await api.deleteDocument(d.id);
      navigate("/knowledge");
    });
  };

  return (
    <div className="page" data-page="knowledge-document">
      <Link to="/knowledge" className="back-link"><ArrowLeft size={14} aria-hidden /> Knowledge Base</Link>
      <div className="doc-header">
        <span className="doc-icon big"><DocIcon type={d.file_type} size={22} /></span>
        <div className="doc-header-main">
          {title === null ? (
            <h1 onDoubleClick={() => setTitle(d.title)} title="Double-click to rename">{d.title}</h1>
          ) : (
            <form onSubmit={(e) => { e.preventDefault(); run(async () => { await api.editDocument(d.id, { title }); setTitle(null); }); }}>
              <input className="input title-input" value={title} autoFocus aria-label="Title"
                onChange={(e) => setTitle(e.target.value)} onBlur={() => setTitle(null)}
                onKeyDown={(e) => e.key === "Escape" && setTitle(null)} />
            </form>
          )}
          <p className="muted small">{d.original_name} · {formatBytes(d.size_bytes)} · imported {formatDateTime(d.created_at)}</p>
        </div>
        <div className="row-actions">
          <button className="btn btn-primary" onClick={ask} disabled={d.status !== "indexed"}>
            <MessageSquare size={15} aria-hidden /> Ask about this document
          </button>
          <button className="icon-btn" title="Save a copy of the original" aria-label="Save a copy" onClick={download}>
            <Download size={15} aria-hidden />
          </button>
          <button className="icon-btn danger" title="Delete" aria-label="Delete document" onClick={remove}>
            <Trash2 size={15} aria-hidden />
          </button>
        </div>
      </div>
      {error && <ErrorMessage message={error} />}
      <div className="stack wide">
        <Card>
          <dl className="facts">
            <dt>Status</dt>
            <dd className={`status-${d.status}`}>{statusText(d)}{d.error ? `: ${d.error}` : ""}
              {d.status === "failed" && <button className="btn btn-sm left-gap" onClick={() => run(() => api.retryDocument(d.id))}>
                <RefreshCw size={13} aria-hidden /> Try again</button>}
            </dd>
            <dt>Category</dt>
            <dd>
              <select value={d.category ?? ""} aria-label="Category"
                onChange={(e) => run(() => api.editDocument(d.id, { category: e.target.value as DocCategory }))}>
                {!d.category && <option value="">Not categorised yet</option>}
                {DOC_CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
              <span className="muted small left-gap">{d.category_source === "auto" ? "suggested by the assistant" : d.category_source === "user" ? "set by you" : ""}</span>
            </dd>
            {d.summary && (<><dt>Summary</dt><dd>{d.summary} <span className="muted small">(written by the assistant)</span></dd></>)}
            <dt>Contents</dt>
            <dd>{d.page_count ? `${d.page_count} ${d.file_type === "xlsx" ? "sheets" : "pages"} · ` : ""}
              {d.char_count?.toLocaleString() ?? 0} characters · {d.chunk_count} passages</dd>
            {d.near_duplicate && (<><dt>Similar</dt><dd className="text-warn">
              Very similar ({Math.round((d.near_duplicate_score ?? 0) * 100)}%) to{" "}
              <Link to={`/knowledge/${d.near_duplicate.id}`}>{d.near_duplicate.title}</Link>. Is this another version?
            </dd></>)}
            {d.conversations.length > 0 && (<><dt>Chats</dt><dd>{d.conversations.map((c, i) => (
              <span key={c.id}>{i > 0 && ", "}<Link to={`/chat/${c.id}`}>{c.title}</Link></span>))}</dd></>)}
          </dl>
        </Card>
        <Card title="Passages" icon={<LibraryIcon size={16} aria-hidden />}
          action={
            <form onSubmit={(e) => { e.preventDefault(); setInDocQuery(inDoc.trim()); }} className="inline-search">
              <label className="search-box">
                <Search size={13} aria-hidden />
                <input value={inDoc} onChange={(e) => { setInDoc(e.target.value); if (!e.target.value) setInDocQuery(""); }}
                  placeholder="Find in this document" aria-label="Find in this document" />
              </label>
            </form>
          }>
          {inDocQuery ? (found.data ? <Results hits={found.data} /> : <Spinner />) : (
            <>
              {chunks.loading && !chunks.data && <Spinner />}
              {chunks.data && chunks.data.chunks.length === 0 && (
                <EmptyState>{d.status === "failed" ? "No text could be read from this file." : "Reading the document…"}</EmptyState>
              )}
              <ol className="chunks">
                {chunks.data?.chunks.map((c) => (
                  <li key={c.id} id={`chunk-${c.id}`} className={c.id === focusChunk ? "focused" : ""}>
                    {c.location && <div className="chunk-loc">{c.location}</div>}
                    <pre className="chunk-text">{c.content}</pre>
                  </li>
                ))}
              </ol>
              {chunks.data && chunks.data.total > chunks.data.chunks.length && (
                <p className="muted small">Showing the first {chunks.data.chunks.length} of {chunks.data.total} passages.
                  Use “Find in this document” to search the rest.</p>
              )}
            </>
          )}
        </Card>
      </div>
    </div>
  );
}

export function KnowledgePage() {
  const { id } = useParams();
  return id ? <DocumentView id={Number(id)} /> : <Library />;
}
