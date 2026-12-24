import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

const settings = { theme: "dark", accent_color: "#10b981", internet_research_enabled: false };
const emptyDashboard = {
  profile: null, recent_conversations: [], pending_tasks: [], upcoming_reminders: [],
  recent_documents: [], recent_agent_activity: [], recent_activity: [],
  memories: { total: 0, awaiting_review: 0 },
};

function mockBackend(initialProfile: null | { display_name: string }) {
  let profile = initialProfile && { ...initialProfile, created_at: "", updated_at: "" };
  const calls: { method: string; path: string; auth: string | null }[] = [];
  const fetchMock = vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = url.replace("http://127.0.0.1:9999", "");
    const method = init.method ?? "GET";
    calls.push({ method, path, auth: new Headers(init.headers).get("Authorization") });
    const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
    if (path === "/api/settings") return json(settings);
    if (path === "/api/profile" && method === "PUT") {
      profile = { display_name: JSON.parse(init.body as string).display_name, created_at: "", updated_at: "" };
      return json({ profile });
    }
    if (path === "/api/profile") return json({ profile });
    if (path === "/api/dashboard") return json({ ...emptyDashboard, profile });
    if (path.startsWith("/api/system/status")) return new Response("{}", { status: 500 });
    if (path.startsWith("/api/database/health")) return new Response("{}", { status: 500 });
    return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

describe("App", () => {
  beforeEach(() => {
    window.personalAI = { apiBase: "http://127.0.0.1:9999", token: "tkn", platform: "darwin", versions: {} };
    window.location.hash = "#/";
  });
  afterEach(() => vi.unstubAllGlobals());

  it("shows onboarding on first run, then the dashboard", async () => {
    const calls = mockBackend(null);
    render(<App />);
    const input = await screen.findByLabelText(/what should your assistant call you/i);
    fireEvent.change(input, { target: { value: "Robin" } });
    fireEvent.click(screen.getByRole("button", { name: /get started/i }));
    await waitFor(() => expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Robin"));
    expect(calls.find((c) => c.method === "PUT")).toBeTruthy();
    expect(calls.every((c) => c.auth === "Bearer tkn")).toBe(true);
    // Theme from settings is applied.
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("navigates to a planned section without fake controls", async () => {
    mockBackend({ display_name: "Robin" });
    render(<App />);
    fireEvent.click(await screen.findByRole("link", { name: /voice assistant/i }));
    expect(await screen.findByText(/arrives in phase 7/i)).toBeInTheDocument();
    expect(document.querySelector('[data-page="voice"] button')).toBeNull();
  });

  it("shows a clear error when the runtime is missing", async () => {
    window.personalAI = undefined;
    window.location.hash = "#/";
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/desktop runtime is not available/i);
  });
});
