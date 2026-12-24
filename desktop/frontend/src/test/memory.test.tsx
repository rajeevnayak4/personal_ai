/* eslint-disable @typescript-eslint/no-explicit-any */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

const settings = {
  theme: "light", accent_color: "#4f6bed", internet_research_enabled: false, chat_model: null,
  temperature: 0.7, context_length: 4096, keep_alive_minutes: 10, thinking_enabled: false,
  custom_instructions: "", ollama_autostart: true, memory_enabled: true, memory_auto_extract: true,
  embedding_model: "nomic-embed-text",
};
const base = {
  source: "conversation:3", confidence: 0.9, is_sensitive: false, source_conversation_id: 3,
  source_message_id: 5, event_date: null, last_used_at: null, use_count: 0,
  created_at: "2026-12-24T00:00:00Z", updated_at: "2026-12-24T00:00:00Z",
};

function backend() {
  let memories: Record<string, any>[] = [
    { ...base, id: 1, category: "personal", topic: "work", status: "confirmed", supersedes_id: null,
      content: "The user works as a junior developer at Xero.", source: "user", source_conversation_id: null },
    { ...base, id: 2, category: "personal", topic: "work", status: "unconfirmed", supersedes_id: 1,
      supersedes_content: "The user works as a junior developer at Xero.",
      content: "The user works as a senior developer at Xero." },
  ];
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const u = new URL(url);
    const path = u.pathname;
    const method = init.method ?? "GET";
    calls.push(`${method} ${path}${u.search}`);
    const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
    if (path === "/api/settings") return json(settings);
    if (path === "/api/profile") return json({ profile: { display_name: "Robin", created_at: "", updated_at: "" } });
    if (path === "/api/memories/stats") {
      const un = memories.filter((m) => m.status === "unconfirmed").length;
      return json({ by_category: { personal: memories.filter((m) => m.status !== "outdated").length, conversational: 0, knowledge: 0 },
        by_status: { confirmed: memories.filter((m) => m.status === "confirmed").length, unconfirmed: un,
          outdated: memories.filter((m) => m.status === "outdated").length },
        total: memories.length, index: { configured_model: "nomic-embed-text", model_installed: true, indexed: 2, total: 2 },
        worker: { queued: 0, running: null, last: null } });
    }
    if (path === "/api/memories/topics") return json({ topics: ["work", "note"], categories: ["personal"] });
    if (path === "/api/memories" && method === "GET") {
      const status = u.searchParams.get("status");
      return json(memories.filter((m) => (status ? m.status === status : m.status !== "outdated")));
    }
    if (path === "/api/memories/2/confirm") {
      memories = memories.map((m) => m.id === 2 ? { ...m, status: "confirmed", supersedes_content: null }
        : m.id === 1 ? { ...m, status: "outdated" } : m);
      return json(memories[1]);
    }
    if (path === "/api/memories" && method === "POST") {
      const body = JSON.parse(init.body as string);
      const m = { ...base, id: 3, status: "confirmed", supersedes_id: null, source: "user", topic: body.topic, ...body };
      memories.push(m);
      return json(m, 201);
    }
    return json({ detail: "not found" }, 404);
  }));
  return { calls };
}

describe("Memory Centre", () => {
  beforeEach(() => {
    window.personalAI = { apiBase: "http://127.0.0.1:9999", token: "tkn", platform: "darwin", versions: {} };
    window.location.hash = "#/memory";
  });
  afterEach(() => vi.unstubAllGlobals());

  it("shows proposals for review and confirms one", async () => {
    const { calls } = backend();
    render(<App />);
    const item = (await screen.findByText("The user works as a senior developer at Xero.")).closest("li")!;
    expect(within(item).getByText(/would replace/i)).toBeInTheDocument();
    expect(within(item).getByText("Needs review")).toBeInTheDocument();
    // Sidebar shows the number awaiting review.
    expect(await screen.findByTitle("1 memories awaiting review")).toBeInTheDocument();
    fireEvent.click(within(item).getByRole("button", { name: /confirm/i }));
    await waitFor(() => expect(calls).toContain("POST /api/memories/2/confirm"));
    await waitFor(() => expect(screen.getByText("Nothing to review.")).toBeInTheDocument());
  });

  it("adds a memory", async () => {
    const { calls } = backend();
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /add memory/i }));
    fireEvent.change(await screen.findByLabelText("Memory"), { target: { value: "I love hiking." } });
    fireEvent.click(screen.getByRole("button", { name: /save memory/i }));
    await waitFor(() => expect(calls).toContain("POST /api/memories"));
  });
});
