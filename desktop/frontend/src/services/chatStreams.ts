// Keeps in-progress replies alive while the user moves between pages or
// conversations. Components subscribe with useChatStream(convId).

import { useSyncExternalStore } from "react";
import { api, type OutgoingAttachment } from "./api";
import type { Message, StreamEvent } from "./types";

export interface StreamState {
  status: "streaming" | "done" | "error";
  model: string | null;
  content: string;
  thinking: string;
  userMessage: Message | null;
  replacedIds: number[];
  error: string | null;
  title: string | null;
  /** The reply is saved; the server may still be finishing up (e.g. writing a title). */
  finalMessage: Message | null;
}

const states = new Map<number, StreamState>();
const controllers = new Map<number, AbortController>();
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

function update(id: number, patch: Partial<StreamState>) {
  const cur = states.get(id);
  if (cur) {
    states.set(id, { ...cur, ...patch });
    emit();
  }
}

function handle(id: number, ev: StreamEvent, onTitle?: (t: string) => void) {
  const cur = states.get(id);
  if (!cur) return;
  switch (ev.type) {
    case "start":
      update(id, { model: ev.model, userMessage: ev.user_message ?? null, replacedIds: ev.replaced_message_ids ?? [] });
      break;
    case "thinking":
      update(id, { thinking: cur.thinking + ev.content });
      break;
    case "token":
      update(id, { content: cur.content + ev.content });
      break;
    case "done":
      update(id, { finalMessage: ev.message });
      break;
    case "title":
      update(id, { title: ev.title });
      onTitle?.(ev.title);
      break;
    case "error":
      update(id, { status: "error", error: ev.detail });
      break;
  }
}

type Kind =
  | { kind: "send"; content: string; attachments: OutgoingAttachment[]; model: string | null }
  | { kind: "regenerate"; model: string | null };

export function isStreaming(id: number) {
  return states.get(id)?.status === "streaming";
}

/** Starts a reply; resolves when the stream ends. Never throws. */
export async function startStream(id: number, req: Kind, onFinish?: () => void, onTitle?: (t: string) => void) {
  if (isStreaming(id)) return;
  const ctrl = new AbortController();
  controllers.set(id, ctrl);
  states.set(id, { status: "streaming", model: null, content: "", thinking: "", userMessage: null,
    replacedIds: [], error: null, title: null, finalMessage: null });
  emit();
  const onEvent = (ev: StreamEvent) => handle(id, ev, onTitle);
  try {
    if (req.kind === "send") {
      await api.sendMessage(id, { content: req.content, attachments: req.attachments, model: req.model }, onEvent, ctrl.signal);
    } else {
      await api.regenerate(id, req.model, onEvent, ctrl.signal);
    }
    if (states.get(id)?.status === "streaming") update(id, { status: "done" });
  } catch (e) {
    if (!(e instanceof DOMException && e.name === "AbortError")) {
      update(id, { status: "error", error: e instanceof Error ? e.message : String(e) });
    } else {
      update(id, { status: "done" });
    }
  } finally {
    controllers.delete(id);
    onFinish?.();
  }
}

export async function stopStream(id: number) {
  try {
    await api.stopGeneration(id);
  } catch {
    controllers.get(id)?.abort();
  }
}

/** Forget a finished stream once its messages have been reloaded. */
export function clearStream(id: number) {
  const s = states.get(id);
  if (s && s.status !== "streaming") {
    states.delete(id);
    emit();
  }
}

export function getStreamError(id: number) {
  return states.get(id)?.error ?? null;
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function useChatStream(id: number | null): StreamState | null {
  return useSyncExternalStore(subscribe, () => (id === null ? null : states.get(id) ?? null));
}

export function useAnyStreaming(): Set<number> {
  const snapshot = useSyncExternalStore(subscribe, () =>
    [...states.entries()].filter(([, s]) => s.status === "streaming").map(([k]) => k).join(","));
  return new Set(snapshot ? snapshot.split(",").map(Number) : []);
}
