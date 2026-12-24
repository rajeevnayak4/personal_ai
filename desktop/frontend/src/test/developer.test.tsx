/* eslint-disable @typescript-eslint/no-explicit-any */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

const settings = {
  theme: "light", accent_color: "#4f6bed", internet_research_enabled: false, chat_model: "llama3.2:3b",
  temperature: 0.7, context_length: 4096, keep_alive_minutes: 10, thinking_enabled: false, custom_instructions: "",
  ollama_autostart: true, memory_enabled: true, memory_auto_extract: true, embedding_model: "nomic-embed-text",
  knowledge_in_chat: true, notifications_enabled: true, default_reminder_time: "09:00", date_order: "dmy",
  agent_model: "qwen2.5-coder:7b", perm_read: "auto", perm_write: "auto", perm_execute: "auto", perm_transmit: "ask",
  perm_control: "trust", agent_save_memory: true,
};
const ROOT = "/Users/me/code";
const file = { path: `${ROOT}/cart.py`, relative: "cart.py", language: "Python", content: "def total():\n    return 0\n",
  size: 20, writable: true, sha256: "x" };

function sse(events: unknown[]) {
  return new Response(events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(""), {
    status: 200, headers: { "Content-Type": "text/event-stream" } });
}

function backend() {
  const calls: { method: string; path: string; body?: any }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const u = new URL(url);
    const method = init.method ?? "GET";
    calls.push({ method, path: u.pathname, body: init.body ? JSON.parse(init.body as string) : undefined });
    const json = (b: unknown, s = 200) => new Response(JSON.stringify(b), { status: s });
    const key = `${method} ${u.pathname}`;
    if (u.pathname === "/api/settings") return json(settings);
    if (u.pathname === "/api/profile") return json({ profile: { display_name: "Robin", created_at: "", updated_at: "" } });
    if (u.pathname === "/api/memories/stats") return json({ by_status: { unconfirmed: 0 } });
    if (key === "GET /api/approvals") return json([]);
    if (key === "GET /api/workspace/roots") return json([{ id: 2, path: ROOT, label: null, access: "readwrite",
      builtin: false, exists: true, created_at: "" }]);
    if (key === "GET /api/developer/tree") return json({ path: ROOT, root: ROOT, root_access: "readwrite",
      entries: [{ name: "cart.py", path: file.path, type: "file", size: 20 }] });
    if (key === "GET /api/developer/analysis") return json({ path: ROOT, name: "code", files: 1, languages: { Python: 1 },
      lines: { Python: 2 }, manifests: ["requirements.txt"], frameworks: ["Flask"], dependencies: {}, readme: null,
      entry_points: [], largest_files: [], test_files: 0, git: null });
    if (key === "GET /api/developer/file") return json(file);
    if (key === "POST /api/developer/ask") return sse([{ type: "context", files: ["cart.py"], auto: false, model: "q" },
      { type: "token", content: "It returns **zero**." }, { type: "done" }]);
    if (key === "POST /api/developer/propose") return sse([{ type: "start", file: "cart.py", model: "q" },
      { type: "token", content: "def total(): ..." },
      { type: "done", proposal: { id: "p1", file: "cart.py", diff: "--- a/cart.py\n+++ b/cart.py\n@@ -1 +1 @@\n-    return 0\n+    return 1\n",
        added: 1, removed: 1, shrunk: false } }]);
    if (key === "POST /api/developer/apply") return json({ applied: true, path: file.path, backup: "/ws/.history/cart.py" });
    if (key === "POST /api/developer/run") return json({ exit_code: 0, stdout: "10\n", stderr: "", seconds: 0.1,
      timed_out: false, truncated: false, run_dir: "/ws/.dev-runs/1", files: [] });
    return json({ detail: "not found" }, 404);
  }));
  return calls;
}

describe("Developer Centre", () => {
  beforeEach(() => {
    window.personalAI = { apiBase: "http://127.0.0.1:9999", token: "tkn", platform: "darwin", versions: {} };
    window.location.hash = "#/developer";
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows the analysis, opens a file and answers about it", async () => {
    const calls = backend();
    render(<App />);
    expect(await screen.findByText("Flask")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /files/i }));
    fireEvent.click(await screen.findByText("cart.py"));
    expect(await screen.findByText(/return 0/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /assistant/i }));
    fireEvent.click(screen.getByRole("radio", { name: "Explain" }));
    fireEvent.change(screen.getByPlaceholderText(/why does the login/i), { target: { value: "What does total do?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText("zero")).toBeInTheDocument();
    const ask = calls.find((c) => c.path === "/api/developer/ask")!.body;
    expect(ask).toMatchObject({ project: ROOT, mode: "explain", files: [file.path], question: "What does total do?" });
  });

  it("shows a diff and applies only when asked", async () => {
    const calls = backend();
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /files/i }));
    fireEvent.click(await screen.findByText("cart.py"));
    await screen.findByText(/return 0/);
    fireEvent.click(screen.getByRole("button", { name: /edit with ai/i }));
    fireEvent.change(screen.getByPlaceholderText(/add input validation/i), { target: { value: "Return one" } });
    fireEvent.click(screen.getByRole("button", { name: /propose change/i }));
    await waitFor(() => expect(document.querySelector("[data-diff] .add")?.textContent).toContain("+    return 1"));
    expect(calls.some((c) => c.path === "/api/developer/apply")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: /apply change/i }));
    await waitFor(() => expect(document.querySelector("[data-applied]")).not.toBeNull());
    expect(calls.find((c) => c.path === "/api/developer/apply")!.body).toEqual({ proposal_id: "p1" });
  });

  it("runs code in the sandbox", async () => {
    const calls = backend();
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /run code/i }));
    fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
    expect(await screen.findByText(/Exit code 0/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/api/developer/run")!.body).toMatchObject({ language: "python", project: ROOT });
  });
});
