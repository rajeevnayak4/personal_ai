// Developer Centre: read a project in an approved folder, ask the local
// coding model about it, review proposed edits as a diff before applying,
// and run snippets in the sandbox.

import {
  ChevronRight, CodeXml, File, FileCode, Folder, FolderOpen, GitBranch, LoaderCircle, Play, Send, Sparkles, Square,
  Wand2,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Markdown } from "../components/chat/Markdown";
import { Card, EmptyState, ErrorMessage, PageHeader, Spinner } from "../components/ui";
import { api } from "../services/api";
import type { DevFile, DevMode, ProjectAnalysis, Proposal, RunResult, TreeEntry, WorkspaceRoot } from "../services/types";

type Tab = "overview" | "files" | "assistant" | "edit" | "run";

const MODES: { id: DevMode; label: string }[] = [
  { id: "question", label: "Ask" }, { id: "explain", label: "Explain" }, { id: "debug", label: "Debug" },
  { id: "refactor", label: "Refactor" }, { id: "generate", label: "Generate" }, { id: "review", label: "Review" },
  { id: "sql", label: "SQL" }, { id: "git", label: "Git" },
];

function Overview({ project }: { project: string }) {
  const [a, setA] = useState<ProjectAnalysis | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setA(null);
    api.devAnalysis(project).then(setA).catch((e: Error) => setError(e.message));
  }, [project]);
  if (error) return <ErrorMessage message={error} />;
  if (!a) return <Spinner label="Reading the project…" />;
  const langs = Object.entries(a.languages);
  return (
    <div className="dev-overview" data-analysis>
      <dl className="facts">
        <dt>Files</dt><dd>{a.files.toLocaleString()} ({a.test_files} test files)</dd>
        <dt>Languages</dt><dd>{langs.length ? langs.map(([k, v]) => `${k} (${v})`).join(", ") : "—"}</dd>
        <dt>Frameworks</dt><dd>{a.frameworks.join(", ") || "—"}</dd>
        <dt>Manifests</dt><dd>{a.manifests.join(", ") || "—"}</dd>
        <dt>Entry points</dt><dd>{a.entry_points.join(", ") || "—"}</dd>
        {a.git && <><dt><GitBranch size={13} aria-hidden /> Git</dt>
          <dd>{a.git.branch} · {a.git.changed_files} changed files</dd></>}
      </dl>
      {Object.entries(a.dependencies).map(([file, deps]) => (
        <p key={file} className="small"><b>{file}</b>: {deps.slice(0, 30).join(", ")}{deps.length > 30 && " …"}</p>
      ))}
      {a.largest_files.length > 0 && (
        <><h3 className="small-heading">Largest files</h3>
          <ul className="plain small">{a.largest_files.map((f) => <li key={f.path}><code>{f.path}</code> — {f.lines} lines</li>)}</ul></>
      )}
      {a.git?.recent_commits.length ? (
        <><h3 className="small-heading">Recent commits</h3>
          <ul className="plain small mono">{a.git.recent_commits.map((c) => <li key={c}>{c}</li>)}</ul></>
      ) : null}
    </div>
  );
}

function TreeNode({ entry, onOpen, selected }: { entry: TreeEntry; onOpen: (p: string) => void; selected: string | null }) {
  const [open, setOpen] = useState(false);
  const [children, setChildren] = useState<TreeEntry[] | null>(null);
  if (entry.type === "file") {
    return (
      <li><button className={`tree-item ${selected === entry.path ? "selected" : ""}`} onClick={() => onOpen(entry.path)}
        data-file={entry.name}>
        <FileCode size={14} aria-hidden /> {entry.name}</button></li>
    );
  }
  const toggle = () => {
    if (!open && !children) api.devTree(entry.path).then((t) => setChildren(t.entries)).catch(() => setChildren([]));
    setOpen(!open);
  };
  return (
    <li>
      <button className="tree-item" onClick={toggle} aria-expanded={open} data-folder={entry.name}>
        <ChevronRight size={13} className={open ? "rot90" : ""} aria-hidden />
        {open ? <FolderOpen size={14} aria-hidden /> : <Folder size={14} aria-hidden />} {entry.name}
      </button>
      {open && (children ? (
        <ul className="tree">{children.map((c) => <TreeNode key={c.path} entry={c} onOpen={onOpen} selected={selected} />)}</ul>
      ) : <Spinner />)}
    </li>
  );
}

function Files({ project, file, setFile }: { project: string; file: DevFile | null; setFile: (f: DevFile | null) => void }) {
  const [entries, setEntries] = useState<TreeEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setEntries(null);
    api.devTree(project).then((t) => setEntries(t.entries)).catch((e: Error) => setError(e.message));
  }, [project]);
  const open = (p: string) => api.devFile(p).then((f) => { setFile(f); setError(null); })
    .catch((e: Error) => setError(e.message));
  return (
    <div className="dev-files">
      <nav className="dev-tree">
        {!entries ? <Spinner /> : entries.length === 0 ? <EmptyState>Empty folder.</EmptyState> :
          <ul className="tree">{entries.map((e) => <TreeNode key={e.path} entry={e} onOpen={open} selected={file?.path ?? null} />)}</ul>}
      </nav>
      <div className="dev-viewer">
        {error && <ErrorMessage message={error} />}
        {file ? (
          <>
            <header><code>{file.relative}</code> <span className="muted small">{file.language ?? "text"} ·
              {" "}{file.writable ? "read and write" : "read only"}</span></header>
            <pre className="code-view" data-viewer>{file.content.split("\n").map((l, i) => (
              <span key={i}><span className="ln">{i + 1}</span>{l}{"\n"}</span>))}</pre>
          </>
        ) : <EmptyState>Choose a file to read it. Use it in the Assistant or Edit tabs.</EmptyState>}
      </div>
    </div>
  );
}

interface Turn { role: "user" | "assistant"; content: string; files?: string[]; mode?: DevMode }

function Assistant({ project, file }: { project: string; file: DevFile | null }) {
  const [mode, setMode] = useState<DevMode>("question");
  const [q, setQ] = useState("");
  const [useFile, setUseFile] = useState(true);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => { setTurns([]); }, [project]);
  const ask = async () => {
    if (!q.trim()) return;
    const question = q.trim();
    const history = turns.map((t) => ({ role: t.role, content: t.content }));
    setTurns((t) => [...t, { role: "user", content: question, mode }, { role: "assistant", content: "" }]);
    setQ("");
    setBusy(true);
    setError(null);
    abort.current = new AbortController();
    try {
      await api.devAsk({ project, question, mode, files: useFile && file ? [file.path] : [], history }, (e) => {
        setTurns((t) => {
          const last = { ...t[t.length - 1] };
          if (e.type === "token") last.content += e.content;
          if (e.type === "context") last.files = e.files;
          if (e.type === "error") setError(e.detail);
          return [...t.slice(0, -1), last];
        });
      }, abort.current.signal);
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    } finally { setBusy(false); }
  };
  return (
    <div className="dev-assistant">
      <div className="segmented" role="radiogroup" aria-label="Mode">
        {MODES.map((m) => (
          <button key={m.id} role="radio" aria-checked={mode === m.id} className={mode === m.id ? "selected" : ""}
            onClick={() => setMode(m.id)}>{m.label}</button>
        ))}
      </div>
      <div className="dev-thread" data-dev-thread>
        {turns.length === 0 && <EmptyState>Ask about this project. The assistant reads the most relevant files (or the
          file you opened) and answers with the local coding model. It can't change anything by itself.</EmptyState>}
        {turns.map((t, i) => (
          <div key={i} className={`dev-turn ${t.role}`} data-role={t.role}>
            {t.role === "user" ? <p><span className="chip">{t.mode}</span> {t.content}</p> : (
              <>
                {t.files && t.files.length > 0 && <p className="muted small">Read: {t.files.join(", ")}</p>}
                {t.content ? <Markdown text={t.content} /> : busy && i === turns.length - 1 && <Spinner label="Thinking…" />}
              </>
            )}
          </div>
        ))}
      </div>
      {error && <ErrorMessage message={error} />}
      <form className="dev-ask" onSubmit={(e) => { e.preventDefault(); ask(); }}>
        <textarea className="input" rows={3} value={q} onChange={(e) => setQ(e.target.value)} data-dev-input
          placeholder="e.g. Why does the login test fail? / Write a function that…"
          onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) ask(); }} />
        <div className="row-actions">
          {file && <label className="setting check small"><input type="checkbox" checked={useFile}
            onChange={(e) => setUseFile(e.target.checked)} /> Include {file.relative}</label>}
          {busy ? (
            <button type="button" className="btn btn-sm" onClick={() => abort.current?.abort()}><Square size={13} aria-hidden /> Stop</button>
          ) : (
            <button className="btn btn-primary btn-sm" disabled={!q.trim()} data-action="dev-ask"><Send size={13} aria-hidden /> Ask</button>
          )}
        </div>
      </form>
    </div>
  );
}

function DiffView({ diff }: { diff: string }) {
  return (
    <pre className="diff" data-diff>{diff.split("\n").map((l, i) => (
      <span key={i} className={l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---")
        ? "del" : l.startsWith("@@") ? "hunk" : ""}>{l}{"\n"}</span>))}</pre>
  );
}

function Edit({ project, file, reload }: { project: string; file: DevFile | null; reload: () => void }) {
  const [instruction, setInstruction] = useState("");
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [applied, setApplied] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => { setProposal(null); setApplied(null); }, [file?.path]);
  if (!file) return <EmptyState>Open a file in the Files tab first.</EmptyState>;
  const propose = async () => {
    setBusy(true); setError(null); setProposal(null); setApplied(null); setProgress(0);
    abort.current = new AbortController();
    try {
      await api.devPropose({ project, file: file.path, instruction }, (e) => {
        if (e.type === "token") setProgress((n) => n + e.content.length);
        if (e.type === "error") setError(e.detail);
        if (e.type === "done") setProposal(e.proposal);
      }, abort.current.signal);
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    } finally { setBusy(false); }
  };
  const apply = () => proposal && api.devApply(proposal.id).then((r) => {
    setApplied(r.backup); setProposal(null); reload();
  }).catch((e: Error) => setError(e.message));
  return (
    <div className="dev-edit">
      <p className="muted small">Describe a change to <code>{file.relative}</code>. The model writes a new version; you
        review the exact diff and nothing is saved until you press Apply{!file.writable &&
          " (this folder is read-only: change it to read and write in the Agent Centre to apply)"}.</p>
      <form onSubmit={(e) => { e.preventDefault(); if (instruction.trim().length >= 3) propose(); }}>
        <textarea className="input" rows={2} value={instruction} onChange={(e) => setInstruction(e.target.value)}
          placeholder="e.g. Add input validation to the total() function" data-edit-input />
        <div className="row-actions">
          {busy ? (
            <><span className="muted small"><LoaderCircle size={13} className="spin" aria-hidden /> Writing… {progress.toLocaleString()} characters
              of about {file.content.length.toLocaleString()}</span>
              <button type="button" className="btn btn-sm" onClick={() => abort.current?.abort()}>Stop</button></>
          ) : (
            <button className="btn btn-primary btn-sm" disabled={instruction.trim().length < 3} data-action="propose">
              <Wand2 size={13} aria-hidden /> Propose change</button>
          )}
        </div>
      </form>
      {error && <ErrorMessage message={error} />}
      {proposal && (
        <div className="proposal" data-proposal>
          <p className="small"><b>+{proposal.added}</b> / <b>−{proposal.removed}</b> lines
            {proposal.shrunk && <span className="warn"> · The new version is much shorter. Check nothing was dropped.</span>}</p>
          <DiffView diff={proposal.diff} />
          <div className="row-actions">
            <button className="btn btn-primary btn-sm" onClick={apply} disabled={!file.writable} data-action="apply">Apply change</button>
            <button className="btn btn-ghost btn-sm" onClick={() => setProposal(null)}>Discard</button>
          </div>
        </div>
      )}
      {applied && <p className="ok small" data-applied>Applied. The previous version was kept at <code>{applied}</code>.</p>}
    </div>
  );
}

function Runner({ project }: { project: string }) {
  const [lang, setLang] = useState<"python" | "javascript">("python");
  const [code, setCode] = useState('print("Hello from the sandbox")\n');
  const [result, setResult] = useState<RunResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = () => {
    setBusy(true); setError(null);
    api.devRun({ language: lang, code, project }).then(setResult).catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <div className="dev-run">
      <p className="muted small">Runs in the macOS sandbox: no network, can read this project but can't change it or
        any of your files, 20 seconds at most. Files it writes stay in a scratch folder in your Workspace.</p>
      <div className="segmented" role="radiogroup" aria-label="Language">
        {(["python", "javascript"] as const).map((l) => (
          <button key={l} role="radio" aria-checked={lang === l} className={lang === l ? "selected" : ""}
            onClick={() => setLang(l)}>{l === "python" ? "Python" : "JavaScript"}</button>
        ))}
      </div>
      <textarea className="input code-input" rows={10} value={code} onChange={(e) => setCode(e.target.value)}
        spellCheck={false} aria-label="Code" data-run-code />
      <div className="row-actions">
        <button className="btn btn-primary btn-sm" onClick={run} disabled={busy || !code.trim()} data-action="run-code">
          {busy ? <LoaderCircle size={13} className="spin" aria-hidden /> : <Play size={13} aria-hidden />} Run</button>
      </div>
      {error && <ErrorMessage message={error} />}
      {result && (
        <div className="run-output" data-run-output>
          <p className={`small ${result.exit_code === 0 ? "ok" : "bad"}`}>
            {result.timed_out ? "Stopped: took too long" : `Exit code ${result.exit_code}`} · {result.seconds}s</p>
          {result.stdout && <pre>{result.stdout}</pre>}
          {result.stderr && <pre className="stderr">{result.stderr}</pre>}
          {result.files.length > 0 && <p className="muted small">Files written: {result.files.join(", ")}</p>}
        </div>
      )}
    </div>
  );
}

export function DeveloperPage() {
  const [roots, setRoots] = useState<WorkspaceRoot[] | null>(null);
  const [project, setProject] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [file, setFile] = useState<DevFile | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sub, setSub] = useState<TreeEntry[] | null>(null);
  useEffect(() => {
    api.roots().then((r) => { setRoots(r); setProject((p) => p ?? r[0]?.path ?? null); })
      .catch((e: Error) => setError(e.message));
  }, []);
  const root = roots?.find((r) => project && (project === r.path || project.startsWith(r.path + "/")));
  useEffect(() => {
    if (!root) return;
    api.devTree(root.path).then((t) => setSub(t.entries.filter((e) => e.type === "folder"))).catch(() => setSub([]));
  }, [root?.path]); // eslint-disable-line react-hooks/exhaustive-deps
  const reloadFile = useCallback(() => { if (file) api.devFile(file.path).then(setFile); }, [file]);
  useEffect(() => { setFile(null); }, [project]);

  return (
    <div className="page developer-page" data-page="developer">
      <PageHeader title="Developer Centre" subtitle="A coding assistant that reads your projects. It proposes; you decide." />
      {error && <ErrorMessage message={error} />}
      {!roots ? <Spinner /> : (
        <Card>
          <div className="dev-pick">
            <label className="setting-label" htmlFor="dev-folder">Folder</label>
            <select id="dev-folder" className="input" value={root?.path ?? ""} data-dev-root
              onChange={(e) => setProject(e.target.value)}>
              {roots.map((r) => <option key={r.id} value={r.path}>{r.path.replace(/^\/Users\/[^/]+/, "~")}</option>)}
            </select>
            {sub && sub.length > 0 && (
              <>
                <label className="setting-label" htmlFor="dev-project">Project</label>
                <select id="dev-project" className="input" value={project ?? ""} onChange={(e) => setProject(e.target.value)}
                  data-dev-project>
                  <option value={root?.path}>(the whole folder)</option>
                  {sub.map((s) => <option key={s.path} value={s.path}>{s.name}</option>)}
                </select>
              </>
            )}
            <span className="muted small">Add project folders in the Agent Centre → Approved folders.</span>
          </div>
        </Card>
      )}
      {project && (
        <>
          <nav className="tabs" aria-label="Developer tools">
            {([["overview", "Overview", Sparkles], ["files", "Files", File], ["assistant", "Assistant", CodeXml],
              ["edit", "Edit with AI", Wand2], ["run", "Run code", Play]] as const).map(([id, label, Icon]) => (
              <button key={id} className={tab === id ? "selected" : ""} onClick={() => setTab(id)}
                aria-current={tab === id} data-tab={id}>
                <Icon size={14} aria-hidden /> {label}
              </button>
            ))}
          </nav>
          <Card>
            {tab === "overview" && <Overview project={project} />}
            {tab === "files" && <Files project={project} file={file} setFile={setFile} />}
            {tab === "assistant" && <Assistant project={project} file={file} />}
            {tab === "edit" && <Edit project={project} file={file} reload={reloadFile} />}
            {tab === "run" && <Runner project={project} />}
          </Card>
        </>
      )}
    </div>
  );
}
