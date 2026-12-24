/* eslint-disable @typescript-eslint/no-explicit-any */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { isoDay } from "../services/format";

const settings = {
  theme: "light", accent_color: "#4f6bed", internet_research_enabled: false, chat_model: "llama3.2:3b",
  temperature: 0.7, context_length: 4096, keep_alive_minutes: 10, thinking_enabled: false,
  custom_instructions: "", ollama_autostart: true, memory_enabled: true, memory_auto_extract: true,
  embedding_model: "nomic-embed-text", knowledge_in_chat: true, notifications_enabled: true,
  default_reminder_time: "09:00", date_order: "dmy",
};
const today = isoDay(new Date());
const tomorrow = isoDay(new Date(Date.now() + 86_400_000));

function task(over: Record<string, unknown> = {}) {
  return {
    id: 1, title: "Water plants", notes: null, status: "todo", priority: "none", due_date: today, due_at: null,
    due_time: null, recurrence: null, recurrence_text: null, project_id: null, project_name: null, goal_id: null,
    goal_title: null, estimate_minutes: null, source: "manual", previous_id: null, completed_at: null,
    created_at: "", updated_at: "", reminders: [], overdue: false, score: 3, ...over,
  };
}

const preview = {
  task: { title: "Call the dentist", priority: "none", due_date: tomorrow, due_time: "09:00", recurrence: null,
    estimate_minutes: null, project_id: null },
  reminders: ["2027-03-10T20:00:00.000Z"], recurrence_text: null,
  project: { id: null, name: "Health", new: true },
  matched: [{ text: "tomorrow", meaning: "date" }, { text: "at 9 AM", meaning: "time 09:00" }],
  warnings: [], intent: "reminder",
};

const summary = (over: Record<string, unknown> = {}) => ({
  today: 1, overdue: 0, next_up: [task()], attention: [], upcoming_reminders: [], timezone: "Pacific/Auckland", ...over,
});

function backend(overrides: Record<string, (init: RequestInit, u: URL) => Response> = {}) {
  const calls: { method: string; path: string; body?: any }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const u = new URL(url);
    const method = init.method ?? "GET";
    calls.push({ method, path: u.pathname + u.search, body: init.body ? JSON.parse(init.body as string) : undefined });
    const key = `${method} ${u.pathname}`;
    if (overrides[key]) return overrides[key](init, u);
    const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
    if (u.pathname === "/api/settings") return json(settings);
    if (u.pathname === "/api/profile") return json({ profile: { display_name: "Robin", created_at: "", updated_at: "" } });
    if (u.pathname === "/api/memories/stats") return json({ by_status: { unconfirmed: 0 } });
    if (key === "GET /api/tasks") return json([task()]);
    if (key === "GET /api/tasks/summary") return json(summary());
    if (key === "GET /api/projects") return json([]);
    if (key === "GET /api/goals") return json([]);
    if (key === "POST /api/tasks/parse") return json(preview);
    if (key === "POST /api/tasks") return json(task({ id: 2, title: "Call the dentist", due_date: tomorrow }), 201);
    return json({ detail: "not found" }, 404);
  }));
  return calls;
}

describe("Tasks", () => {
  beforeEach(() => {
    window.personalAI = { apiBase: "http://127.0.0.1:9999", token: "tkn", platform: "darwin", versions: {} };
    window.location.hash = "#/tasks";
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows how a typed task was understood and saves exactly that", async () => {
    const calls = backend();
    render(<App />);
    expect((await screen.findAllByText("Water plants")).length).toBeGreaterThan(0);
    fireEvent.change(screen.getByLabelText("New task"), { target: { value: "remind me tomorrow at 9 AM to call the dentist #health" } });
    const box = await waitFor(() => {
      const el = document.querySelector("[data-task-preview]");
      if (!el) throw new Error("no preview");
      return el as HTMLElement;
    });
    expect(within(box).getByDisplayValue("Call the dentist")).toBeInTheDocument();
    expect(within(box).getByDisplayValue("09:00")).toBeInTheDocument();
    expect(within(box).getByText(/new project/)).toBeInTheDocument();
    expect(within(box).getByLabelText(/remind me/i)).toBeChecked();
    expect(calls.some((c) => c.method === "POST" && c.path === "/api/tasks")).toBe(false); // nothing saved yet
    fireEvent.change(within(box).getByDisplayValue("Call the dentist"), { target: { value: "Call Dr Lee" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/api/tasks")).toBe(true));
    const body = calls.find((c) => c.method === "POST" && c.path === "/api/tasks")!.body;
    expect(body).toMatchObject({ title: "Call Dr Lee", due_date: tomorrow, due_time: "09:00", remind_at_due: true,
      new_project: "Health", source: "typed" });
  });

  it("shows parse warnings instead of guessing silently", async () => {
    backend({
      "POST /api/tasks/parse": () => new Response(JSON.stringify({ ...preview, reminders: [],
        task: { ...preview.task, due_time: "19:00" }, project: null, intent: "task",
        warnings: ["“at 7” has no am/pm; assumed 7 pm."] }), { status: 200 }),
    });
    render(<App />);
    fireEvent.change(await screen.findByLabelText("New task"), { target: { value: "dinner at 7" } });
    expect(await screen.findByText(/assumed 7 pm/)).toBeInTheDocument();
  });

  it("completing a repeating task shows its next occurrence", async () => {
    const calls = backend({
      "GET /api/tasks": () => new Response(JSON.stringify([task({ recurrence: "FREQ=WEEKLY", recurrence_text: "every week" })])),
      "POST /api/tasks/1/complete": () => new Response(JSON.stringify({
        task: task({ status: "done" }), next: task({ id: 5, due_date: tomorrow, recurrence: "FREQ=WEEKLY" }) })),
    });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Complete “Water plants”" }));
    expect(await screen.findByText(/Next “Water plants”/)).toHaveTextContent("Tomorrow");
    expect(calls.some((c) => c.path === "/api/tasks/1/complete")).toBe(true);
  });

  it("reminders that went off can be snoozed", async () => {
    const calls = backend({
      "GET /api/tasks/summary": () => new Response(JSON.stringify(summary({ attention: [{ id: 9, task_id: 1,
        title: "Stretch", remind_at: new Date().toISOString(), fired_at: new Date().toISOString(), due_date: today,
        due_at: null, priority: "high" }] }))),
      "POST /api/reminders/9/snooze": () => new Response("{}"),
    });
    render(<App />);
    const panel = await waitFor(() => {
      const el = document.querySelector("[data-attention]");
      if (!el) throw new Error("no panel");
      return el as HTMLElement;
    });
    expect(within(panel).getByText("Stretch")).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: "10 min" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/api/reminders/9/snooze")?.body).toEqual({ minutes: 10 }));
  });
});

describe("Projects", () => {
  beforeEach(() => {
    window.personalAI = { apiBase: "http://127.0.0.1:9999", token: "tkn", platform: "darwin", versions: {} };
    window.location.hash = "#/projects";
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("lists projects with progress and logs numeric goal progress", async () => {
    const goal = { id: 4, title: "Save for a bike", notes: null, kind: "numeric", target_value: 1000, current_value: 250,
      unit: "$", target_date: null, status: "active", project_id: null, project_name: null, created_at: "", updated_at: "",
      progress: { current: 250, target: 1000, percent: 25 }, reached: false };
    const calls = backend({
      "GET /api/projects": () => new Response(JSON.stringify([{ id: 3, name: "House move", description: null,
        status: "active", priority: "high", target_date: null, created_at: "", updated_at: "", goal_count: 0,
        progress: { total: 4, done: 1, open: 3, overdue: 1, next_due: today, percent: 25 } }])),
      "GET /api/goals": () => new Response(JSON.stringify([goal])),
      "GET /api/goals/4": () => new Response(JSON.stringify({ ...goal, history: [], tasks: [] })),
      "POST /api/goals/4/progress": () => new Response(JSON.stringify({ ...goal, history: [], tasks: [] })),
    });
    render(<App />);
    expect(await screen.findByText("House move")).toBeInTheDocument();
    expect(screen.getByText(/1 of 4 tasks done \(25%\)/)).toBeInTheDocument();
    expect(screen.getByText(/1 overdue/)).toBeInTheDocument();
    expect(screen.getByText(/250 of 1000 \$/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Save for a bike/ }));
    fireEvent.change(await screen.findByLabelText("Amount"), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("button", { name: /Log/ }));
    await waitFor(() => expect(calls.find((c) => c.path === "/api/goals/4/progress")?.body).toEqual({ add: 100, note: "" }));
  });
});
