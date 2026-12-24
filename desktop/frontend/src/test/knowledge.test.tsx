/* eslint-disable @typescript-eslint/no-explicit-any */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

const settings = {
  theme: "light", accent_color: "#4f6bed", internet_research_enabled: false, chat_model: "llama3.2:3b",
  temperature: 0.7, context_length: 4096, keep_alive_minutes: 10, thinking_enabled: false,
  custom_instructions: "", ollama_autostart: true, memory_enabled: true, memory_auto_extract: true,
  embedding_model: "nomic-embed-text", knowledge_in_chat: true,
};
const doc = {
  id: 7, title: "Tenancy agreement", original_name: "Tenancy agreement.pdf", file_type: "pdf",
  mime_type: "application/pdf", size_bytes: 52_000, category: "legal", category_source: "auto",
  summary: "A residential tenancy agreement.", status: "indexed", error: null, page_count: 3, char_count: 4200,
  chunk_count: 5, embedded_chunks: 5, near_duplicate_of: null, near_duplicate_score: null,
  created_at: "2026-12-24T00:00:00Z", updated_at: "2026-12-24T00:00:00Z",
};
const generated = {
  id: 3, kind: "resume", title: "Resume for Robin", model: "llama3.2:3b", instructions: "",
  created_at: "2026-12-24T00:00:00Z", updated_at: "2026-12-24T00:00:00Z", chars: 40,
  content: "# Robin\n\n- Developer at Xero\n- Led a team at Contoso\n\nPhone: [Your phone number]",
  sources: { memories: [{ id: 1, content: "The user is a developer at Xero." }], passages: [] },
  placeholders: ["[Your phone number]"], unverified: ["Contoso"], unsupported: ["Led a team at Contoso"],
};

function sse(events: unknown[]) {
  return new Response(events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(""), {
    status: 200, headers: { "Content-Type": "text/event-stream" },
  });
}

function backend(overrides: Record<string, (init: RequestInit, u: URL) => Response> = {}) {
  const calls: { method: string; path: string; body?: any }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const u = new URL(url);
    const method = init.method ?? "GET";
    calls.push({ method, path: u.pathname + u.search, body: init.body });
    const key = `${method} ${u.pathname}`;
    if (overrides[key]) return overrides[key](init, u);
    const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
    if (u.pathname === "/api/settings") return json(settings);
    if (u.pathname === "/api/profile") return json({ profile: { display_name: "Robin", created_at: "", updated_at: "" } });
    if (u.pathname === "/api/memories/stats") {
      return json({ by_category: {}, by_status: { confirmed: 4, unconfirmed: 0, outdated: 0 }, total: 4,
        index: { configured_model: "nomic-embed-text", model_installed: true, indexed: 4, total: 4 },
        worker: { queued: 0, running: null, last: null } });
    }
    if (u.pathname === "/api/knowledge/stats") {
      return json({ documents: 1, bytes: 52000, chunks: 5, by_status: { indexed: 1 }, by_category: { legal: 1 },
        index: { configured_model: "nomic-embed-text", model_installed: true, embedded: 5, chunks: 5 }, queued: [],
        settings: { knowledge_in_chat: true } });
    }
    if (key === "GET /api/knowledge/documents") return json([doc]);
    if (key === "GET /api/knowledge/documents/7") return json({ ...doc, near_duplicate: null, conversations: [] });
    if (key === "GET /api/knowledge/documents/7/chunks") {
      return json({ total: 1, chunks: [{ id: 41, document_id: 7, chunk_index: 0, page: 2, location: "page 2",
        content: "The tenant must give at least 21 days' written notice." }] });
    }
    if (key === "GET /api/knowledge/search") {
      return json([{ id: 41, document_id: 7, chunk_index: 0, page: 2, location: "page 2", title: "Tenancy agreement",
        file_type: "pdf", content: "The tenant must give at least 21 days' written notice.", score: 0.76,
        match: "meaning + keywords" }]);
    }
    if (key === "POST /api/conversations") return json({ id: 12, title: "New conversation", messages: [],
      documents: [{ id: 7, title: "Tenancy agreement", file_type: "pdf" }] }, 201);
    if (key === "GET /api/documents") return json([generated]);
    if (key === "GET /api/documents/3") return json(generated);
    if (u.pathname === "/api/runtime") return json({ reachable: true, installed: true });
    if (u.pathname === "/api/models") return json({ reachable: true, models: [] });
    if (u.pathname === "/api/conversations") return json([]);
    return json({ detail: "not found" }, 404);
  }));
  return calls;
}

describe("Knowledge Base", () => {
  beforeEach(() => {
    window.personalAI = { apiBase: "http://127.0.0.1:9999", token: "tkn", platform: "darwin", versions: {} };
    window.location.hash = "#/knowledge";
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it("lists documents and searches inside them", async () => {
    backend();
    render(<App />);
    expect(await screen.findByText("Tenancy agreement")).toBeInTheDocument();
    expect(screen.getByText("Ready")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search documents"), { target: { value: "notice period" } });
    const hit = await screen.findByText(/21 days' written notice/, {}, { timeout: 2000 });
    expect(hit.closest("li")!.querySelector("a")!.getAttribute("href")).toBe("#/knowledge/7?chunk=41");
  });

  it("imports files and explains duplicates and unsupported types", async () => {
    const calls = backend({
      "POST /api/knowledge/documents": (_init, u) => {
        const name = u.searchParams.get("name");
        if (name === "copy.pdf") {
          return new Response(JSON.stringify({ detail: { message: "“Tenancy agreement.pdf” is already in your library.", document: doc } }), { status: 409 });
        }
        if (name === "old.doc") {
          return new Response(JSON.stringify({ detail: "Old Word (.doc) files can't be read." }), { status: 422 });
        }
        return new Response(JSON.stringify({ ...doc, id: 8, title: "notes", status: "pending" }), { status: 201 });
      },
    });
    render(<App />);
    const input = await screen.findByLabelText("Import files");
    const files = [new File(["%PDF"], "notes.pdf"), new File(["%PDF"], "copy.pdf"), new File(["x"], "old.doc")];
    fireEvent.change(input, { target: { files } });
    expect(await screen.findByText(/Already in your library/)).toBeInTheDocument();
    expect(await screen.findByText(/Old Word/)).toBeInTheDocument();
    expect(screen.getByText(/: Imported/)).toBeInTheDocument();
    const upload = calls.find((c) => c.path.startsWith("/api/knowledge/documents?name=notes.pdf"))!;
    expect(upload.body).toBeInstanceOf(File);
  });

  it("opens a document and starts a chat focused on it", async () => {
    const calls = backend();
    window.location.hash = "#/knowledge/7?chunk=41";
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Tenancy agreement" })).toBeInTheDocument();
    const passage = await screen.findByText(/21 days' written notice/);
    expect(passage.closest("li")).toHaveClass("focused");
    fireEvent.click(screen.getByRole("button", { name: /ask about this document/i }));
    await waitFor(() => expect(window.location.hash).toBe("#/chat/12"));
    const create = calls.find((c) => c.method === "POST" && c.path === "/api/conversations")!;
    expect(JSON.parse(create.body)).toEqual({ document_ids: [7] });
  });
});

describe("Documents", () => {
  beforeEach(() => {
    window.personalAI = { apiBase: "http://127.0.0.1:9999", token: "tkn", platform: "darwin", versions: {} };
    window.location.hash = "#/documents";
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it("writes a document and shows what to check", async () => {
    const calls = backend({
      "POST /api/documents/generate": () => sse([
        { type: "start", model: "llama3.2:3b", facts: 4, passages: 0 },
        { type: "token", content: "# Robin" },
        { type: "done", document: generated },
      ]),
    });
    render(<App />);
    expect(await screen.findByText(/4 confirmed memories/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: "Cover letter" }));
    fireEvent.change(screen.getByLabelText("Instructions"), { target: { value: "Frontend role at Xero" } });
    fireEvent.click(screen.getByRole("button", { name: /write cover letter/i }));
    await waitFor(() => expect(window.location.hash).toBe("#/documents/3"));
    const body = JSON.parse(calls.find((c) => c.path === "/api/documents/generate")!.body);
    expect(body).toMatchObject({ kind: "cover_letter", instructions: "Frontend role at Xero", include_sensitive: false });
    await screen.findByText("Before you send it");
    const checks = document.querySelector(".doc-checks") as HTMLElement;
    expect(within(checks).getByText("[Your phone number]")).toBeInTheDocument();
    expect(within(checks).getByText("Contoso")).toBeInTheDocument();
    expect(within(checks).getByText("Led a team at Contoso")).toBeInTheDocument();
  });
});
