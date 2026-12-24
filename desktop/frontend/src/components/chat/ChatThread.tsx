import { BookOpen, Brain, Download, FileText, Pencil, Sparkles, Trash2 } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useApp } from "../../context/AppContext";
import type { ApiState } from "../../hooks/useApi";
import { api, type OutgoingAttachment } from "../../services/api";
import { clearStream, startStream, stopStream, useChatStream } from "../../services/chatStreams";
import type { Conversation, Message, ModelsResponse } from "../../services/types";
import { ErrorMessage, Spinner } from "../ui";
import { Markdown } from "./Markdown";
import { Composer } from "./Composer";
import { MessageView, StreamingMessage } from "./MessageView";

interface PendingSend {
  content: string;
  attachments: OutgoingAttachment[];
  model: string | null;
}

function download(filename: string, mime: string, content: string) {
  const url = URL.createObjectURL(new Blob([content], { type: mime }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function RuntimeBanner({ models }: { models: ApiState<ModelsResponse> }) {
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const data = models.data;
  if (!data) return null;
  if (!data.runtime.reachable) {
    return (
      <div className="banner">
        <span>
          Ollama, the local AI engine, is not running.
          {!data.runtime.installed && " It is not installed: run scripts/install-ollama.sh."}
        </span>
        {data.runtime.installed && (
          <button className="btn btn-sm" disabled={starting} onClick={async () => {
            setStarting(true);
            setError(null);
            try {
              await api.startRuntime();
              models.reload();
            } catch (e) {
              setError(e instanceof Error ? e.message : String(e));
            } finally {
              setStarting(false);
            }
          }}>{starting ? "Starting…" : "Start Ollama"}</button>
        )}
        {error && <ErrorMessage message={error} />}
      </div>
    );
  }
  if (!data.installed.some((m) => m.capabilities.includes("completion"))) {
    return (
      <div className="banner">
        <span>No chat model is installed yet.</span>
        <Link className="btn btn-sm" to="/settings/models">Download a model</Link>
      </div>
    );
  }
  return null;
}

export function ChatThread({ convId, models, onChanged }: {
  convId: number | null;
  models: ApiState<ModelsResponse>;
  onChanged: () => void;
}) {
  const { settings } = useApp();
  const navigate = useNavigate();
  const location = useLocation();
  const stream = useChatStream(convId);
  const [conv, setConv] = useState<Conversation | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [model, setModel] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [summarizing, setSummarizing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);

  const load = useCallback(async () => {
    if (convId === null) return;
    try {
      setConv(await api.getConversation(convId));
      setLoadError(null);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : String(e));
    }
  }, [convId]);

  useEffect(() => {
    load();
  }, [load]);

  // Pick the model: the conversation's, else the default, else the first installed.
  const installed = useMemo(
    () => (models.data?.installed ?? []).filter((m) => m.capabilities.includes("completion")), [models.data]);
  useEffect(() => {
    if (model && installed.some((m) => m.name === model)) return;
    const names = installed.map((m) => m.name);
    const pick = [conv?.model, settings.chat_model].find((n) => n && names.includes(n)) ?? names[0] ?? null;
    setModel(pick);
  }, [installed, conv?.model, settings.chat_model, model]);

  // When a reply finishes, reload the saved messages and forget the stream.
  useEffect(() => {
    if (convId === null || !stream || stream.status === "streaming") return;
    if (stream.status === "error") setStreamError(stream.error);
    load().then(() => clearStream(convId));
    onChanged();
  }, [stream?.status, convId, load, onChanged]); // eslint-disable-line react-hooks/exhaustive-deps

  const send = useCallback((content: string, attachments: OutgoingAttachment[], m: string | null) => {
    if (convId === null) return;
    setStreamError(null);
    stickToBottom.current = true;
    startStream(convId, { kind: "send", content, attachments, model: m }, undefined, onChanged);
  }, [convId, onChanged]);

  // A message typed on the "new chat" screen is carried over after creation.
  useEffect(() => {
    const pending = (location.state as { pendingSend?: PendingSend } | null)?.pendingSend;
    if (pending && convId !== null) {
      navigate(location.pathname, { replace: true, state: null });
      send(pending.content, pending.attachments, pending.model);
    }
  }, [convId]); // eslint-disable-line react-hooks/exhaustive-deps

  const onSend = async (content: string, attachments: OutgoingAttachment[]) => {
    if (convId !== null) return send(content, attachments, model);
    try {
      const created = await api.createConversation();
      onChanged();
      navigate(`/chat/${created.id}`, { state: { pendingSend: { content, attachments, model } } });
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  };

  const regenerate = () => {
    if (convId === null) return;
    setStreamError(null);
    startStream(convId, { kind: "regenerate", model }, undefined, onChanged);
  };

  const messages: Message[] = useMemo(() => {
    const list = (conv?.messages ?? []).filter((m) => !stream?.replacedIds.includes(m.id));
    if (stream?.userMessage && !list.some((m) => m.id === stream.userMessage!.id)) list.push(stream.userMessage);
    if (stream?.finalMessage && !list.some((m) => m.id === stream.finalMessage!.id)) list.push(stream.finalMessage);
    return list;
  }, [conv, stream?.replacedIds, stream?.userMessage, stream?.finalMessage]);

  // "streaming": tokens are arriving. "finishing": reply saved, server wrapping up.
  const streaming = stream?.status === "streaming" && !stream.finalMessage;
  const finishing = stream?.status === "streaming" && !!stream.finalMessage;

  // A reply started elsewhere (e.g. before a reload) is still running: poll until it's saved.
  useEffect(() => {
    if (!conv?.generating || stream) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [conv?.generating, stream, load]);

  // Follow the reply as it streams, unless the user has scrolled up.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && stickToBottom.current) el.scrollTop = el.scrollHeight;
  }, [messages, stream?.content, stream?.thinking]);

  const onScroll = () => {
    const el = scroller.current;
    if (el) stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  const rename = async (e: FormEvent) => {
    e.preventDefault();
    if (convId === null || renaming === null) return;
    try {
      await api.renameConversation(convId, renaming);
      setRenaming(null);
      await load();
      onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    }
  };

  const remove = async () => {
    if (convId === null || !conv) return;
    if (!window.confirm(`Delete "${conv.title}" and its attachments permanently? This cannot be undone.\n\n` +
      "Memories learned from it stay in the Memory Centre.")) return;
    try {
      await api.deleteConversation(convId);
      onChanged();
      navigate("/chat");
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  };

  const exportAs = async (format: "markdown" | "json") => {
    if (convId === null) return;
    try {
      const out = await api.exportConversation(convId, format);
      download(out.filename, out.mime, out.content);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  };

  const summarize = async () => {
    if (convId === null) return;
    setSummarizing(true);
    setActionError(null);
    try {
      await api.summarize(convId);
      await load();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setSummarizing(false);
    }
  };

  const lastAssistantId = [...messages].reverse().find((m) => m.role === "assistant")?.id;
  const ready = !!models.data?.runtime.reachable && installed.length > 0;
  const title = stream?.title ?? conv?.title ?? "New conversation";

  if (loadError) {
    return <section className="thread"><div className="thread-empty"><ErrorMessage message={loadError} onRetry={load} /></div></section>;
  }

  return (
    <section className="thread" aria-label="Conversation">
      {convId !== null && (
        <header className="thread-header">
          {renaming !== null ? (
            <form onSubmit={rename} className="rename-form">
              <input autoFocus value={renaming} maxLength={120} onChange={(e) => setRenaming(e.target.value)}
                onBlur={() => setRenaming(null)} onKeyDown={(e) => e.key === "Escape" && setRenaming(null)}
                aria-label="Conversation title" />
            </form>
          ) : (
            <h1 className="thread-title" title={title}>{title}</h1>
          )}
          {conv?.documents && conv.documents.length > 0 && (
            <div className="focus-chips" aria-label="Documents this chat is about">
              {conv.documents.map((d) => (
                <span key={d.id} className="chip">
                  <BookOpen size={12} aria-hidden />
                  <Link to={`/knowledge/${d.id}`}>{d.title}</Link>
                  <button className="chip-x" aria-label={`Stop focusing on ${d.title}`} title="Stop focusing on this document"
                    onClick={async () => {
                      try {
                        const r = await api.setConversationDocuments(convId,
                          conv.documents!.filter((x) => x.id !== d.id).map((x) => x.id));
                        setConv({ ...conv, documents: r.documents });
                      } catch (e) {
                        setActionError(e instanceof Error ? e.message : String(e));
                      }
                    }}>×</button>
                </span>
              ))}
            </div>
          )}
          <div className="thread-actions">
            <button className="icon-btn" title="Rename" aria-label="Rename" onClick={() => setRenaming(conv?.title ?? "")}>
              <Pencil size={15} aria-hidden />
            </button>
            <button className="icon-btn" title="Summarise conversation" aria-label="Summarise conversation"
              onClick={summarize} disabled={summarizing || streaming || finishing || messages.length === 0 || !ready}>
              <Sparkles size={15} aria-hidden />
            </button>
            <button className="icon-btn" title="Learn memories from this conversation" aria-label="Learn memories from this conversation"
              disabled={messages.length === 0} onClick={async () => {
                try {
                  const r = await api.learnFromConversation(convId);
                  setNotice(`Scanning ${r.queued} message${r.queued === 1 ? "" : "s"} for things to remember. ` +
                    "New memories will appear in the Memory Centre for review.");
                } catch (e) {
                  setActionError(e instanceof Error ? e.message : String(e));
                }
              }}>
              <Brain size={15} aria-hidden />
            </button>
            <button className="icon-btn" title="Export as Markdown" aria-label="Export as Markdown" onClick={() => exportAs("markdown")}>
              <Download size={15} aria-hidden />
            </button>
            <button className="icon-btn" title="Export as JSON" aria-label="Export as JSON" onClick={() => exportAs("json")}>
              <FileText size={15} aria-hidden />
            </button>
            <button className="icon-btn danger" title="Delete conversation" aria-label="Delete conversation" onClick={remove}>
              <Trash2 size={15} aria-hidden />
            </button>
          </div>
        </header>
      )}

      <div className="thread-scroll" ref={scroller} onScroll={onScroll}>
        <div className="thread-inner">
          <RuntimeBanner models={models} />
          {summarizing && <Spinner label="Summarising… this can take a little while on CPU." />}
          {conv?.summary && (
            <details className="summary-panel" open>
              <summary><Sparkles size={14} aria-hidden /> Summary</summary>
              <Markdown text={conv.summary} />
            </details>
          )}
          {convId !== null && !conv && <Spinner />}
          {(convId === null || (conv && messages.length === 0 && !streaming)) && (
            <div className="thread-empty">
              <h2>What can I help you with?</h2>
              <p className="muted">Everything stays on this Mac. Replies come from {model ?? "a local model"} via Ollama.</p>
            </div>
          )}
          {messages.map((m) => (
            <MessageView key={m.id} message={m} convId={m.conversation_id}
              canRegenerate={m.id === lastAssistantId && !streaming && !finishing && ready} onRegenerate={regenerate} />
          ))}
          {streaming && <StreamingMessage content={stream!.content} thinking={stream!.thinking} model={stream!.model} />}
          {conv?.generating && !stream && <p className="muted">A reply is still being generated…</p>}
          {streamError && <ErrorMessage message={streamError} />}
          {actionError && <ErrorMessage message={actionError} />}
          {notice && <p className="muted small">{notice}</p>}
        </div>
      </div>

      <div className="thread-composer">
        <Composer models={models.data?.installed ?? []} model={model} onModelChange={setModel}
          streaming={streaming} disabled={!ready} busy={finishing} onSend={onSend}
          onStop={() => convId !== null && stopStream(convId)} />
      </div>
    </section>
  );
}
