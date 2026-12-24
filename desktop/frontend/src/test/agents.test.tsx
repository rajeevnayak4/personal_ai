/* eslint-disable @typescript-eslint/no-explicit-any */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

const settings = {
  theme: "light", accent_color: "#4f6bed", internet_research_enabled: false, chat_model: "llama3.2:3b",
  temperature: 0.7, context_length: 4096, keep_alive_minutes: 10, thinking_enabled: false,
  custom_instructions: "", ollama_autostart: true, memory_enabled: true, memory_auto_extract: true,
  embedding_model: "nomic-embed-text", knowledge_in_chat: true, notifications_enabled: true,
  default_reminder_time: "09:00", date_order: "dmy", agent_model: "qwen2.5-coder:7b", perm_read: "auto",
  perm_write: "auto", perm_execute: "auto", perm_transmit: "ask", perm_control: "trust", agent_save_memory: true,
};

const status = {
  model: "qwen2.5-coder:7b", preferred_model: "qwen2.5-coder:7b", using_preferred: true, model_error: null,
  sandbox: true, accessibility: false, workspace: "/Users/me/Personal AI Workspace", current: null,
  permissions: {}, pending_approvals: 1,
};

const step = (over: Record<string, unknown>) => ({
  id: 1, position: 1, round: 1, tool: "list_folder", args: { path: "." }, why: "See what's there", capability: "read",
  risk: "routine", risk_reason: "Reading inside the approved folder", status: "done",
  output: { text: "a.txt\nb.txt" }, error: null, verified: null, verify_note: null, attempts: 1,
  started_at: null, finished_at: null, ...over,
});

const approval = {
  id: 7, execution_id: 3, step_id: 2, action: "create_note", risk_level: "sensitive",
  reason: "The first time the agent uses Notes, it asks you.", status: "pending", decided_at: null, created_at: "",
  detail: { tool: "create_note", args: { title: "Groceries", body: "milk" }, why: "Save the list", position: 2,
    trust_app: "notes", capability: "control" },
};

const waiting = {
  id: 3, instruction: "Note my groceries", goal: "Save a grocery note", status: "awaiting_approval",
  model: "qwen2.5-coder:7b", summary: null, created_at: new Date().toISOString(), finished_at: null, error: null,
  rounds: 1, memory_id: null, started_at: null, result: null, active: false,
  steps: [step({}), step({ id: 2, position: 2, tool: "create_note", args: approval.detail.args, risk: "sensitive",
    status: "awaiting_approval", output: null, capability: "control" })],
  approvals: [approval],
};

const finished = {
  ...waiting, status: "partial", summary: "1 of 2 steps completed. Failed: step 2 (create_note).",
  approvals: [{ ...approval, status: "approved" }],
  steps: [step({}), step({ id: 2, position: 2, tool: "create_note", status: "failed", error: "Notes isn't allowed",
    output: null })],
  result: { changed: [{ path: "/Users/me/Personal AI Workspace/list.md", action: "created" }] },
};

function backend(run: () => any) {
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
    if (key === "GET /api/approvals") return json(run().approvals.filter((a: any) => a.status === "pending"));
    if (key === "GET /api/agents/status") return json(status);
    if (key === "GET /api/agents") return json([{ id: 3, instruction: run().instruction, goal: run().goal,
      status: run().status, model: null, summary: null, created_at: run().created_at, finished_at: null, steps: 2, done: 1,
      waiting: 1 }]);
    if (key === "GET /api/agents/3") return json(run());
    if (key === "POST /api/agents") return json({ ...waiting, id: 3 }, 202);
    if (key === "POST /api/approvals/7") return json({ ...approval, status: "approved" });
    if (key === "GET /api/workspace/roots") return json([{ id: 1, path: "/Users/me/Personal AI Workspace", label: null,
      access: "readwrite", builtin: true, exists: true, created_at: "" }]);
    if (key === "GET /api/apps/trusted") return json([]);
    if (key === "POST /api/workspace/roots") return json({ detail: "This folder holds the app's own data" }, 422);
    return json({ detail: "not found" }, 404);
  }));
  return calls;
}

describe("Agent Centre", () => {
  beforeEach(() => {
    window.personalAI = { apiBase: "http://127.0.0.1:9999", token: "tkn", platform: "darwin", versions: {} };
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("starts a task and shows its plan with risk levels and the approval card", async () => {
    window.location.hash = "#/agents";
    const calls = backend(() => waiting);
    render(<App />);
    fireEvent.change(await screen.findByPlaceholderText(/what should the assistant do/i),
      { target: { value: "Note my groceries" } });
    await waitFor(() => expect(screen.getByRole("button", { name: /start task/i })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: /start task/i }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/api/agents")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.path === "/api/agents")!.body).toEqual({ instruction: "Note my groceries" });
    const card = await waitFor(() => {
      const el = document.querySelector("[data-approval='7']");
      if (!el) throw new Error("no approval card");
      return el as HTMLElement;
    });
    expect(within(card).getByText(/first time the agent uses Notes/)).toBeInTheDocument();
    expect(within(card).getByText("Groceries")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: /always allow notes/i })).toBeInTheDocument();
    expect(document.querySelectorAll("[data-step]").length).toBe(2);
    expect(screen.getAllByText("Asks first").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Routine").length).toBeGreaterThan(0);
    // Pending approvals show on the sidebar.
    await waitFor(() => expect(document.querySelector(".nav-badge-alert")?.textContent).toBe("1"));
    fireEvent.click(within(card).getByRole("button", { name: /always allow notes/i }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/approvals/7")).toBe(true));
    expect(calls.find((c) => c.path === "/api/approvals/7")!.body).toEqual({ decision: "approve", always: true });
  });

  it("reports failures honestly in the finished run", async () => {
    window.location.hash = "#/agents/3";
    backend(() => finished);
    render(<App />);
    const summary = await waitFor(() => {
      const el = document.querySelector("[data-summary]");
      if (!el) throw new Error("no summary");
      return el as HTMLElement;
    });
    expect(within(summary).getByText(/Failed: step 2/)).toBeInTheDocument();
    expect(within(summary).getByText(/list\.md/)).toBeInTheDocument();
    expect(screen.getByText("Partly done", { selector: ".run-head .run-status" })).toBeInTheDocument();
    expect(screen.getByText(/Notes isn't allowed/)).toBeInTheDocument(); // failed steps open by default
  });

  it("explains how to allow screen control and shows refused folders", async () => {
    window.location.hash = "#/agents";
    backend(() => finished);
    render(<App />);
    expect(await screen.findByText(/Screen control not allowed yet/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Folder path"), { target: { value: "~/Library" } });
    fireEvent.submit(screen.getByLabelText("Folder path").closest("form")!);
    expect(await screen.findByText(/app's own data/)).toBeInTheDocument();
  });
});
