import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ChatThread } from "../components/chat/ChatThread";
import { ConversationList } from "../components/chat/ConversationList";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { useAnyStreaming } from "../services/chatStreams";

export function ChatPage() {
  const { id } = useParams();
  const convId = id && /^\d+$/.test(id) ? Number(id) : null;
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const streaming = useAnyStreaming();

  useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 250);
    return () => clearTimeout(t);
  }, [query]);

  const list = useApi(() => api.listConversations(debounced || undefined), [debounced]);
  const models = useApi(() => api.models(), [], 15_000);
  const reloadList = list.reload;
  const onChanged = useCallback(() => reloadList(), [reloadList]);

  // ⌘N starts a new conversation.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "n") {
        e.preventDefault();
        navigate("/chat");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate]);

  return (
    <div className="chat-layout" data-page="chat">
      <ConversationList items={list.data} loading={list.loading} error={list.error} query={query}
        onQuery={setQuery} onNew={() => navigate("/chat")} streaming={streaming} onRetry={list.reload} />
      <ChatThread key={convId ?? "new"} convId={convId} models={models} onChanged={onChanged} />
    </div>
  );
}
