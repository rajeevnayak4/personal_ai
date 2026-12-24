import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

const settings = {
  theme: "light", accent_color: "#4f6bed", internet_research_enabled: false, chat_model: null,
  temperature: 0.7, context_length: 4096, keep_alive_minutes: 10, thinking_enabled: false,
  custom_instructions: "", ollama_autostart: true,
};
const models = {
  runtime: { reachable: true, version: "0.40.25", url: "http://127.0.0.1:11434", installed: true, binary: "/x", managed_by_app: true },
  installed: [{ name: "llama3.2:3b", size_bytes: 2e9, parameter_size: "3.2B", quantization: "Q4_K_M", family: "llama",
    modified_at: null, capabilities: ["completion"], loaded: false, loaded_bytes: null, est_ram_gb: 3.2, fit: "good" }],
  running: [], default_model: null,
};

function sse(events: object[]) {
  const enc = new TextEncoder();
  return new Response(new ReadableStream({
    start(c) {
      for (const e of events) c.enqueue(enc.encode(`data: ${JSON.stringify(e)}\n\n`));
      c.close();
    },
  }), { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

function backend() {
  const messages: object[] = [];
  let title = "New conversation";
  const conv = () => ({ id: 7, title, model: "llama3.2:3b", summary: null, archived: 0, created_at: "2026-12-24T00:00:00Z",
    updated_at: "2026-12-24T00:00:00Z", message_count: messages.length, messages, generating: false });
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = url.replace("http://127.0.0.1:9999", "");
    const method = init.method ?? "GET";
    const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
    if (path === "/api/settings") return json(settings);
    if (path === "/api/profile") return json({ profile: { display_name: "Robin", created_at: "", updated_at: "" } });
    if (path === "/api/models") return json(models);
    if (path.startsWith("/api/conversations?") || path === "/api/conversations" && method === "GET")
      return json(messages.length ? [conv()] : []);
    if (path === "/api/conversations" && method === "POST") return json(conv(), 201);
    if (path === "/api/conversations/7" && method === "GET") return json(conv());
    if (path === "/api/conversations/7/messages") {
      const body = JSON.parse(init.body as string);
      bodies.push(body);
      const user = { id: 1, conversation_id: 7, role: "user", content: body.content, model: null, metadata: {}, created_at: "2026-12-24T00:00:00Z" };
      const reply = { id: 2, conversation_id: 7, role: "assistant", content: "Hi **Robin**!", model: "llama3.2:3b",
        metadata: { tokens_per_second: 10.5 }, created_at: "2026-12-24T00:00:01Z" };
      messages.push(user, reply);
      title = "Greeting";
      return sse([
        { type: "start", model: "llama3.2:3b", user_message: user },
        { type: "token", content: "Hi " }, { type: "token", content: "**Robin**!" },
        { type: "done", message: reply }, { type: "title", title: "Greeting" },
      ]);
    }
    return json({ detail: "not found" }, 404);
  }));
  return { bodies };
}

describe("Chat", () => {
  beforeEach(() => {
    window.personalAI = { apiBase: "http://127.0.0.1:9999", token: "tkn", platform: "darwin", versions: {} };
    window.location.hash = "#/chat";
    Element.prototype.scrollTo = () => {};
  });
  afterEach(() => vi.unstubAllGlobals());

  it("creates a conversation, streams the reply and renders Markdown", async () => {
    const { bodies } = backend();
    render(<App />);
    const box = await screen.findByLabelText("Message");
    await waitFor(() => expect(box).not.toBeDisabled());
    fireEvent.change(box, { target: { value: "Hello" } });
    fireEvent.keyDown(box, { key: "Enter" });

    await waitFor(() => expect(window.location.hash).toBe("#/chat/7"));
    expect(await screen.findByRole("heading", { name: "Greeting" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/10.5 tok\/s/)).toBeInTheDocument());
    expect(screen.getByText("Robin", { selector: "strong" })).toBeInTheDocument();
    expect(screen.getByText("Hello", { selector: ".user-text" })).toBeInTheDocument();
    expect(bodies[0]).toMatchObject({ content: "Hello", model: "llama3.2:3b", attachments: [] });
  });

  it("shift+enter does not send", async () => {
    const { bodies } = backend();
    render(<App />);
    const box = await screen.findByLabelText("Message");
    await waitFor(() => expect(box).not.toBeDisabled());
    fireEvent.change(box, { target: { value: "draft" } });
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    expect(bodies).toHaveLength(0);
  });
});
