import { ArrowUp, Paperclip, Square, X } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { OutgoingAttachment } from "../../services/api";
import { formatBytes } from "../../services/format";
import type { InstalledModel } from "../../services/types";

const IMAGE_EXT = /\.(png|jpe?g|gif|webp)$/i;
const MAX_IMAGE = 10 * 1024 * 1024;
const MAX_TEXT = 512 * 1024;

interface Pending extends OutgoingAttachment {
  size: number;
}

function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",", 2)[1] ?? "");
    r.onerror = () => reject(r.error);
    r.readAsDataURL(file);
  });
}

export function Composer({ models, model, onModelChange, streaming, disabled, busy = false, onSend, onStop }: {
  models: InstalledModel[];
  model: string | null;
  onModelChange: (m: string) => void;
  streaming: boolean;
  disabled: boolean;
  /** Briefly true after a reply while the server finishes up; sending waits. */
  busy?: boolean;
  onSend: (content: string, attachments: OutgoingAttachment[]) => void;
  onStop: () => void;
}) {
  const [text, setText] = useState("");
  const [files, setFiles] = useState<Pending[]>([]);
  const [error, setError] = useState<string | null>(null);
  const ref = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 240)}px`;
  }, [text]);

  useEffect(() => ref.current?.focus(), []);

  const chatModels = models.filter((m) => m.capabilities.includes("completion"));
  const current = chatModels.find((m) => m.name === model);
  const hasImage = files.some((f) => IMAGE_EXT.test(f.name));
  const visionWarning = hasImage && current && !current.capabilities.includes("vision");
  const canSend = !disabled && !streaming && !busy && (text.trim().length > 0 || files.length > 0);

  const send = () => {
    if (!canSend) return;
    onSend(text.trim(), files.map(({ name, data_base64 }) => ({ name, data_base64 })));
    setText("");
    setFiles([]);
    setError(null);
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  };

  const addFiles = async (list: FileList | null) => {
    if (!list) return;
    setError(null);
    const next: Pending[] = [];
    for (const f of Array.from(list)) {
      const limit = IMAGE_EXT.test(f.name) ? MAX_IMAGE : MAX_TEXT;
      if (f.size > limit) {
        setError(`${f.name} is larger than ${formatBytes(limit)}.`);
        continue;
      }
      next.push({ name: f.name, size: f.size, data_base64: await readBase64(f) });
    }
    setFiles((cur) => [...cur, ...next].slice(0, 5));
  };

  return (
    <div className="composer">
      {files.length > 0 && (
        <div className="composer-files">
          {files.map((f, i) => (
            <span key={`${f.name}-${i}`} className="att-chip">
              {f.name} · {formatBytes(f.size)}
              <button className="icon-btn" aria-label={`Remove ${f.name}`} onClick={() => setFiles(files.filter((_, j) => j !== i))}>
                <X size={12} aria-hidden />
              </button>
            </span>
          ))}
        </div>
      )}
      {visionWarning && <p className="composer-warning">{current!.name} can't see images. Pick a vision model, or remove the image.</p>}
      {error && <p className="composer-warning">{error}</p>}
      <textarea
        ref={ref}
        rows={1}
        value={text}
        placeholder={disabled ? "Local AI is not ready" : "Message your assistant…  (Enter to send, Shift+Enter for a new line)"}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKey}
        disabled={disabled}
        aria-label="Message"
      />
      <div className="composer-bar">
        <input ref={fileInput} type="file" multiple hidden onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }}
          accept="image/png,image/jpeg,image/gif,image/webp,.pdf,.docx,.xlsx,.txt,.md,.csv,.json,.py,.js,.ts,.tsx,.jsx,.java,.sql,.html,.css,.yaml,.yml,.xml,.sh,.c,.cpp,.go,.rs,.rb,.php,.swift,.kt" />
        <button className="icon-btn" title="Attach images or text files" aria-label="Attach files"
          onClick={() => fileInput.current?.click()} disabled={disabled || streaming}>
          <Paperclip size={16} aria-hidden />
        </button>
        <select className="model-select" value={model ?? ""} onChange={(e) => onModelChange(e.target.value)}
          aria-label="Model" disabled={streaming || chatModels.length === 0}>
          {chatModels.length === 0 && <option value="">No models installed</option>}
          {chatModels.map((m) => (
            <option key={m.name} value={m.name}>
              {m.name}{m.capabilities.includes("vision") ? " · images" : ""}
            </option>
          ))}
        </select>
        <span className="push-right" />
        {streaming ? (
          <button className="send-btn stop" onClick={onStop} title="Stop generating" aria-label="Stop generating">
            <Square size={14} aria-hidden fill="currentColor" />
          </button>
        ) : (
          <button className="send-btn" onClick={send} disabled={!canSend} title="Send" aria-label="Send">
            <ArrowUp size={16} aria-hidden />
          </button>
        )}
      </div>
    </div>
  );
}
