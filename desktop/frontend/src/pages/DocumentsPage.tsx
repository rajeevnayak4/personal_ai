import { Download, FilePlus2, FileText, Info, Pencil, Save, Sparkles, Square, Trash2 } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Markdown } from "../components/chat/Markdown";
import { Card, EmptyState, ErrorMessage, PageHeader, Spinner } from "../components/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { relativeTime } from "../services/format";
import type { DocKind, GeneratedDocument } from "../services/types";

const KINDS: { id: DocKind; label: string; hint: string }[] = [
  { id: "resume", label: "Resume", hint: "Paste the job advert to tailor it (optional)." },
  { id: "cover_letter", label: "Cover letter", hint: "Paste the job advert and anything you want to stress." },
  { id: "report", label: "Report", hint: "What should the report cover? Pick the documents it should draw on." },
  { id: "email", label: "Email", hint: "Who is it to, and what should it say?" },
  { id: "other", label: "Other", hint: "Describe the document you want." },
];
const KIND_LABEL = Object.fromEntries(KINDS.map((k) => [k.id, k.label])) as Record<DocKind, string>;

function download(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function safeName(title: string) {
  return title.replace(/[^\w\- ]/g, "_").trim() || "document";
}

function printableHtml(title: string, body: string) {
  const esc = title.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
  return `<!doctype html><html><head><meta charset="utf-8"><title>${esc}</title><style>
    body { font: 11pt/1.45 -apple-system, "Helvetica Neue", Arial, sans-serif; color: #111; margin: 0; }
    h1 { font-size: 20pt; margin: 0 0 6pt; } h2 { font-size: 13pt; margin: 14pt 0 4pt; border-bottom: 1px solid #ccc; padding-bottom: 2pt; }
    h3 { font-size: 11.5pt; margin: 10pt 0 3pt; } p { margin: 0 0 6pt; } ul, ol { margin: 0 0 6pt 16pt; padding: 0; }
    li { margin: 0 0 2pt; } table { border-collapse: collapse; margin: 6pt 0; } th, td { border: 1px solid #bbb; padding: 3pt 6pt; }
    code, pre { font-family: Menlo, monospace; font-size: 9.5pt; } a { color: #111; text-decoration: none; }
    .copy-btn, button { display: none !important; }
  </style></head><body>${body}</body></html>`;
}

function NewDocument() {
  const navigate = useNavigate();
  const [kind, setKind] = useState<DocKind>("resume");
  const [title, setTitle] = useState("");
  const [instructions, setInstructions] = useState("");
  const [docIds, setDocIds] = useState<number[]>([]);
  const [sensitive, setSensitive] = useState(false);
  const [text, setText] = useState("");
  const [phase, setPhase] = useState<"idle" | "reading" | "writing">("idle");
  const [info, setInfo] = useState<{ facts: number; passages: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const library = useApi(() => api.knowledgeDocuments());
  const memories = useApi(() => api.memoryStats());
  useEffect(() => () => abort.current?.abort(), []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setText("");
    setInfo(null);
    setPhase("reading");
    const ctrl = new AbortController();
    abort.current = ctrl;
    try {
      await api.generateDocument({ kind, title: title.trim() || undefined, instructions, document_ids: docIds,
        include_sensitive: sensitive }, (ev) => {
        if (ev.type === "start") setInfo({ facts: ev.facts, passages: ev.passages });
        else if (ev.type === "token") {
          setPhase("writing");
          setText((t) => t + ev.content);
        } else if (ev.type === "done") navigate(`/documents/${ev.document.id}`);
        else if (ev.type === "error") setError(ev.detail);
      }, ctrl.signal);
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setPhase("idle");
      abort.current = null;
    }
  };

  const confirmed = memories.data?.by_status.confirmed ?? 0;
  const ready = (library.data ?? []).filter((d) => d.status === "indexed");
  const working = phase !== "idle";

  return (
    <div className="stack wide">
      <Card title="New document" icon={<FilePlus2 size={16} aria-hidden />}>
        <form className="writer-form" onSubmit={submit}>
          <div className="kind-picker" role="radiogroup" aria-label="Document type">
            {KINDS.map((k) => (
              <button type="button" key={k.id} role="radio" aria-checked={kind === k.id} disabled={working}
                className={kind === k.id ? "selected" : ""} onClick={() => setKind(k.id)}>{k.label}</button>
            ))}
          </div>
          <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} disabled={working}
            placeholder={`Title (optional), e.g. “${KIND_LABEL[kind]} for the Xero application”`} aria-label="Title" maxLength={200} />
          <textarea className="textarea" rows={6} value={instructions} disabled={working} maxLength={20000}
            onChange={(e) => setInstructions(e.target.value)} aria-label="Instructions"
            placeholder={KINDS.find((k) => k.id === kind)!.hint} />
          {ready.length > 0 && (
            <fieldset className="doc-picker" disabled={working}>
              <legend>Also use these documents (optional)</legend>
              {ready.slice(0, 30).map((d) => (
                <label key={d.id} className="check small">
                  <input type="checkbox" checked={docIds.includes(d.id)}
                    onChange={(e) => setDocIds((ids) => e.target.checked ? [...ids, d.id].slice(0, 10) : ids.filter((x) => x !== d.id))} />
                  {d.title}
                </label>
              ))}
            </fieldset>
          )}
          <label className="check small">
            <input type="checkbox" checked={sensitive} disabled={working} onChange={(e) => setSensitive(e.target.checked)} />
            Include memories marked sensitive (health, money…)
          </label>
          <div className="writer-note">
            <Info size={14} aria-hidden />
            <span>Written only from your <Link to="/memory">{confirmed} confirmed memor{confirmed === 1 ? "y" : "ies"}</Link>
              {docIds.length ? `, ${docIds.length} selected document${docIds.length === 1 ? "" : "s"}` : ""} and the
              instructions above. Anything missing becomes a <code>[placeholder]</code> for you to fill in.
              {confirmed === 0 && " Add facts about yourself in the Memory Centre first for a useful result."}</span>
          </div>
          <div className="row-actions">
            {working ? (
              <button type="button" className="btn" onClick={() => abort.current?.abort()}>
                <Square size={13} aria-hidden /> Stop
              </button>
            ) : (
              <button type="submit" className="btn btn-primary"><Sparkles size={15} aria-hidden /> Write {KIND_LABEL[kind].toLowerCase()}</button>
            )}
            {phase === "reading" && <Spinner label={info ? `Reading ${info.facts} facts and ${info.passages} passages…` : "Gathering your information…"} />}
          </div>
          {error && <ErrorMessage message={error} />}
        </form>
      </Card>
      {text && (
        <Card title="Writing…">
          <div className="doc-preview" data-streaming><Markdown text={text} /></div>
        </Card>
      )}
    </div>
  );
}

function Checks({ doc }: { doc: GeneratedDocument }) {
  if (!doc.placeholders.length && !doc.unverified.length && !doc.unsupported.length) {
    return <p className="check-ok small">Every name, number and statement traces back to your information. No placeholders left.</p>;
  }
  return (
    <div className="doc-checks">
      {doc.placeholders.length > 0 && (
        <div>
          <h4>Fill in ({doc.placeholders.length})</h4>
          <div className="chips">{doc.placeholders.map((p) => <span key={p} className="chip">{p}</span>)}</div>
        </div>
      )}
      {doc.unverified.length > 0 && (
        <div>
          <h4 className="text-warn">Names and numbers not in your information</h4>
          <div className="chips">{doc.unverified.map((p) => <span key={p} className="chip warn">{p}</span>)}</div>
        </div>
      )}
      {doc.unsupported.length > 0 && (
        <div>
          <h4 className="text-warn">Statements to check: your information doesn't say this</h4>
          <ul className="unsupported">{doc.unsupported.map((s) => <li key={s}>{s}</li>)}</ul>
        </div>
      )}
      <p className="muted small">The assistant was told to use only your facts, but small models still make things up
        sometimes. These checks are done without the model; edit or remove anything that isn't true.</p>
    </div>
  );
}

function Editor({ id }: { id: number }) {
  const navigate = useNavigate();
  const doc = useApi(() => api.writtenDocument(id), [id]);
  const [mode, setMode] = useState<"preview" | "edit">("preview");
  const [draft, setDraft] = useState<string | null>(null);
  const [title, setTitle] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const preview = useRef<HTMLDivElement>(null);
  useEffect(() => {
    setDraft(null);
    setMode("preview");
    setNotice(null);
  }, [id]);

  if (doc.error) return <ErrorMessage message={doc.error} />;
  if (!doc.data) return <Spinner />;
  const d = doc.data;
  const content = draft ?? d.content;
  const dirty = draft !== null && draft !== d.content;

  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    setNotice(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  const save = () => run(async () => {
    setSaving(true);
    try {
      doc.setData(await api.saveWrittenDocument(d.id, { content }));
      setDraft(null);
    } finally {
      setSaving(false);
    }
  });
  const exportPdf = () => run(async () => {
    if (!window.personalAI?.savePdf) throw new Error("PDF export needs the desktop app.");
    if (mode !== "preview") setMode("preview");
    await new Promise((r) => setTimeout(r, 50));
    const html = preview.current?.innerHTML ?? "";
    const r = await window.personalAI.savePdf(printableHtml(d.title, html), safeName(d.title));
    if (r.saved) setNotice(`Saved ${r.saved}`);
  });

  return (
    <div className="stack wide" data-written-doc={d.id}>
      <Card>
        <div className="doc-header writer-header">
          <div className="doc-header-main">
            {title === null ? (
              <h2 onDoubleClick={() => setTitle(d.title)} title="Double-click to rename">{d.title}</h2>
            ) : (
              <form onSubmit={(e) => { e.preventDefault(); run(async () => { doc.setData(await api.saveWrittenDocument(d.id, { title })); setTitle(null); }); }}>
                <input className="input title-input" value={title} autoFocus aria-label="Title"
                  onChange={(e) => setTitle(e.target.value)} onBlur={() => setTitle(null)} />
              </form>
            )}
            <p className="muted small">{KIND_LABEL[d.kind]} · written by {d.model} · {relativeTime(d.updated_at)}</p>
            {!dirty && (d.placeholders.length + d.unverified.length + d.unsupported.length > 0) && (
              <button className="link-btn small check-summary"
                onClick={() => document.getElementById("doc-checks")?.scrollIntoView?.({ behavior: "smooth" })}>
                {[
                  d.placeholders.length && `${d.placeholders.length} to fill in`,
                  d.unverified.length && `${d.unverified.length} name${d.unverified.length === 1 ? "" : "s"}/number${d.unverified.length === 1 ? "" : "s"} to verify`,
                  d.unsupported.length && `${d.unsupported.length} statement${d.unsupported.length === 1 ? "" : "s"} to check`,
                ].filter(Boolean).join(" · ")} ↓
              </button>
            )}
          </div>
          <div className="row-actions">
            <div className="segmented" role="tablist">
              <button role="tab" aria-selected={mode === "preview"} className={mode === "preview" ? "selected" : ""}
                onClick={() => setMode("preview")}>Preview</button>
              <button role="tab" aria-selected={mode === "edit"} className={mode === "edit" ? "selected" : ""}
                onClick={() => setMode("edit")}><Pencil size={12} aria-hidden /> Edit</button>
            </div>
            {dirty && <button className="btn btn-sm btn-primary" onClick={save} disabled={saving}>
              <Save size={13} aria-hidden /> {saving ? "Saving…" : "Save"}</button>}
          </div>
        </div>
        {mode === "edit" ? (
          <textarea className="textarea doc-editor" value={content} onChange={(e) => setDraft(e.target.value)}
            aria-label="Document text (Markdown)" spellCheck />
        ) : (
          <div className="doc-preview" ref={preview}><Markdown text={content} /></div>
        )}
        <div className="row-actions top-gap">
          <span className="muted small">Export:</span>
          <button className="btn btn-sm" disabled={dirty} title={dirty ? "Save first" : undefined}
            onClick={() => run(async () => download(await api.exportWrittenDocument(d.id, "docx"), `${safeName(d.title)}.docx`))}>
            <Download size={13} aria-hidden /> Word</button>
          <button className="btn btn-sm" disabled={dirty} onClick={exportPdf}><Download size={13} aria-hidden /> PDF</button>
          <button className="btn btn-sm" onClick={() => download(new Blob([content], { type: "text/markdown" }), `${safeName(d.title)}.md`)}>
            <Download size={13} aria-hidden /> Markdown</button>
          <span className="push-right" />
          <button className="icon-btn danger" aria-label="Delete document" title="Delete" onClick={() => {
            if (!window.confirm(`Delete “${d.title}”?`)) return;
            run(async () => { await api.deleteWrittenDocument(d.id); navigate("/documents"); });
          }}><Trash2 size={15} aria-hidden /></button>
        </div>
        {notice && <p className="small text-ok">{notice}</p>}
        {error && <ErrorMessage message={error} />}
      </Card>
      <div id="doc-checks" />
      <Card title="Before you send it" icon={<Info size={16} aria-hidden />}>
        {dirty ? <p className="muted small">Save to re-check your edits.</p> : <Checks doc={d} />}
        <details className="sources-used">
          <summary>Written from {d.sources.memories?.length ?? 0} memories
            {d.sources.passages?.length ? ` and ${d.sources.passages.length} passages` : ""}</summary>
          <ul>
            {d.sources.memories?.map((m) => <li key={`m${m.id}`}>{m.content}</li>)}
            {d.sources.passages?.map((p) => (
              <li key={`p${p.chunk_id}`}><Link to={`/knowledge/${p.document_id}?chunk=${p.chunk_id}`}>
                [{p.n}] {p.title}{p.location ? `, ${p.location}` : ""}</Link></li>
            ))}
          </ul>
          {d.instructions && <p className="muted small">Instructions: {d.instructions.slice(0, 400)}{d.instructions.length > 400 ? "…" : ""}</p>}
        </details>
      </Card>
    </div>
  );
}

export function DocumentsPage() {
  const { id } = useParams();
  const list = useApi(() => api.writtenDocuments(), [id]);
  return (
    <div className="page" data-page="documents">
      <PageHeader title="Documents" subtitle="Resumes, cover letters, reports and emails written from your own information.">
        {id && <Link to="/documents" className="btn btn-primary"><FilePlus2 size={15} aria-hidden /> New document</Link>}
      </PageHeader>
      <div className="writer-layout">
        <aside className="writer-list">
          <h3>Your documents</h3>
          {list.error && <ErrorMessage message={list.error} />}
          {list.data && list.data.length === 0 && <EmptyState>None yet.</EmptyState>}
          <ul>
            {list.data?.map((d) => (
              <li key={d.id}>
                <Link to={`/documents/${d.id}`} className={Number(id) === d.id ? "active" : ""}>
                  <FileText size={14} aria-hidden />
                  <span><span className="doc-title">{d.title}</span>
                    <span className="muted small">{KIND_LABEL[d.kind]} · {relativeTime(d.updated_at)}</span></span>
                </Link>
              </li>
            ))}
          </ul>
        </aside>
        <section className="writer-main">{id ? <Editor id={Number(id)} /> : <NewDocument />}</section>
      </div>
    </div>
  );
}

