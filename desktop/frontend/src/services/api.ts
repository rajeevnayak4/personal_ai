// Typed client for the local backend. The address and per-launch token come
// from the Electron preload script (window.personalAI).

import { parseSSE } from "./sse";
import type {
  ActivityEntry, AppSettings, Backup, CatalogEntry, Conversation, ConversationSummary, DashboardData,
  DatabaseHealth, DocCategory, DocKind, FocusDocument, GeneratedDocument, GeneratedDocumentSummary, KnowledgeDocument,
  KnowledgeDocumentDetail, KnowledgeStats, Chunk, SearchHit, WriterEvent, Memory, MemoryCategory, MemoryDetail, MemoryStats, MemoryStatus, ModelsResponse, Profile,
  PullJob, RuntimeInfo, StreamEvent, SystemStatus,
  Agenda, AttentionReminder, Goal, GoalDetail, NewTask, PlanEvent, Plan, PlanPeriod, Project, ProjectDetail, SuggestedTask,
  Task, TaskPreview, TaskSummary, TaskView, UpcomingReminder,
  AgentRun, AgentRunSummary, AgentStatus, Approval, DevAskEvent, DevFile, DevMode, ProjectAnalysis, ProposeEvent,
  RunResult, ToolInfo, TreeEntry, TrustedApp, WorkspaceRoot,
} from "./types";

declare global {
  interface Window {
    personalAI?: {
      apiBase: string | null;
      token: string | null;
      platform: string;
      versions: Record<string, string>;
      savePdf?: (html: string, name: string) => Promise<{ saved: string | null }>;
      onNavigate?: (callback: (path: string) => void) => () => void;
      pickFolder?: () => Promise<string | null>;
    };
  }
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number | null) {
    super(message);
  }
}

function runtime() {
  const rt = window.personalAI;
  if (!rt?.apiBase || !rt.token) {
    throw new ApiError(
      "The desktop runtime is not available. Start the app with `npm run dev` or `npm start` in the desktop folder.",
      null,
    );
  }
  return rt as { apiBase: string; token: string };
}

async function raw(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  const { apiBase, token } = runtime();
  const binary = body instanceof Blob;
  let res: Response;
  try {
    res = await fetch(`${apiBase}${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${token}`,
        ...(body !== undefined ? { "Content-Type": binary ? "application/octet-stream" : "application/json" } : {}),
      },
      body: body === undefined ? undefined : binary ? (body as Blob) : JSON.stringify(body),
      signal,
    });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw new ApiError("Cannot reach the local backend. It may have stopped; try restarting the app.", null);
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") detail = data.detail;
      else if (Array.isArray(data.detail)) detail = data.detail.map((d: { msg: string }) => d.msg).join("; ");
      else if (data.detail && typeof data.detail.message === "string") detail = data.detail.message;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(detail, res.status);
  }
  return res;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await raw(method, path, body);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** POST that answers with server-sent events; calls onEvent for each. */
async function stream<E = StreamEvent>(path: string, body: unknown, onEvent: (e: E) => void, signal: AbortSignal) {
  const res = await raw("POST", path, body, signal);
  if (!res.body) throw new ApiError("Empty response from backend", null);
  for await (const ev of parseSSE<E>(res.body)) onEvent(ev);
}

/** Error from a 409 duplicate import: carries the document already in the library. */
export class DuplicateError extends ApiError {
  constructor(message: string, readonly existing: KnowledgeDocument) {
    super(message, 409);
  }
}

const enc = encodeURIComponent;

export interface OutgoingAttachment {
  name: string;
  data_base64: string;
}

export const api = {
  health: () => request<{ status: string; version: string }>("GET", "/api/health"),
  systemStatus: () => request<SystemStatus>("GET", "/api/system/status"),
  activity: (limit = 50) => request<ActivityEntry[]>("GET", `/api/activity?limit=${limit}`),

  getProfile: () => request<{ profile: Profile | null }>("GET", "/api/profile"),
  saveProfile: (display_name: string) =>
    request<{ profile: Profile }>("PUT", "/api/profile", { display_name }),

  getSettings: () => request<AppSettings>("GET", "/api/settings"),
  updateSettings: (patch: Partial<AppSettings>) => request<AppSettings>("PATCH", "/api/settings", patch),

  dashboard: () => request<DashboardData>("GET", "/api/dashboard"),

  databaseHealth: () => request<DatabaseHealth>("GET", "/api/database/health"),
  listBackups: () => request<Backup[]>("GET", "/api/database/backups"),
  createBackup: () => request<Backup>("POST", "/api/database/backups"),

  // Conversations
  listConversations: (q?: string) =>
    request<ConversationSummary[]>("GET", `/api/conversations${q ? `?q=${enc(q)}` : ""}`),
  createConversation: (document_ids: number[] = []) =>
    request<Conversation>("POST", "/api/conversations", { document_ids }),
  setConversationDocuments: (id: number, document_ids: number[]) =>
    request<{ documents: FocusDocument[] }>("PUT", `/api/conversations/${id}/documents`, { document_ids }),
  getConversation: (id: number) => request<Conversation>("GET", `/api/conversations/${id}`),
  renameConversation: (id: number, title: string) =>
    request<ConversationSummary>("PATCH", `/api/conversations/${id}`, { title }),
  deleteConversation: (id: number) => request<void>("DELETE", `/api/conversations/${id}`),
  summarize: (id: number) => request<{ summary: string }>("POST", `/api/conversations/${id}/summary`),
  exportConversation: (id: number, format: "markdown" | "json") =>
    request<{ filename: string; mime: string; content: string }>(
      "GET", `/api/conversations/${id}/export?format=${format}`),
  stopGeneration: (id: number) => request<{ stopped: boolean }>("POST", `/api/conversations/${id}/stop`),
  sendMessage: (id: number, body: { content: string; attachments: OutgoingAttachment[]; model?: string | null },
    onEvent: (e: StreamEvent) => void, signal: AbortSignal) =>
    stream(`/api/conversations/${id}/messages`, body, onEvent, signal),
  regenerate: (id: number, model: string | null, onEvent: (e: StreamEvent) => void, signal: AbortSignal) =>
    stream(`/api/conversations/${id}/regenerate`, { model }, onEvent, signal),
  attachmentBlob: async (convId: number, attId: string) =>
    (await raw("GET", `/api/conversations/${convId}/attachments/${enc(attId)}`)).blob(),

  // Memory
  memories: (f: { category?: MemoryCategory; status?: MemoryStatus; q?: string } = {}) => {
    const p = new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][]);
    return request<Memory[]>("GET", `/api/memories${p.size ? `?${p}` : ""}`);
  },
  memoryStats: () => request<MemoryStats>("GET", "/api/memories/stats"),
  memoryTopics: () => request<{ topics: string[]; categories: MemoryCategory[] }>("GET", "/api/memories/topics"),
  memory: (id: number) => request<MemoryDetail>("GET", `/api/memories/${id}`),
  addMemory: (m: { content: string; category: MemoryCategory; topic?: string | null; is_sensitive?: boolean;
    event_date?: string | null }) => request<Memory>("POST", "/api/memories", m),
  editMemory: (id: number, patch: Partial<Pick<Memory, "content" | "category" | "topic" | "is_sensitive" | "event_date">>) =>
    request<Memory>("PATCH", `/api/memories/${id}`, patch),
  confirmMemory: (id: number) => request<Memory>("POST", `/api/memories/${id}/confirm`),
  outdateMemory: (id: number) => request<Memory>("POST", `/api/memories/${id}/outdated`),
  restoreMemory: (id: number) => request<Memory>("POST", `/api/memories/${id}/restore`),
  deleteMemory: (id: number) => request<void>("DELETE", `/api/memories/${id}`),
  exportMemories: () => request<Record<string, unknown>>("GET", "/api/memories/export"),
  importMemories: (data: unknown) =>
    request<{ imported: number; duplicates: number; skipped: number }>("POST", "/api/memories/import", data),
  reindexMemories: () => request<{ queued: boolean }>("POST", "/api/memories/reindex"),
  learnFromConversation: (id: number) => request<{ queued: number }>("POST", `/api/memories/learn/${id}`),

  // Knowledge Base
  knowledgeDocuments: (category?: DocCategory) =>
    request<KnowledgeDocument[]>("GET", `/api/knowledge/documents${category ? `?category=${category}` : ""}`),
  knowledgeDocument: (id: number) => request<KnowledgeDocumentDetail>("GET", `/api/knowledge/documents/${id}`),
  knowledgeChunks: (id: number, offset = 0, limit = 200) =>
    request<{ total: number; chunks: Chunk[] }>("GET",
      `/api/knowledge/documents/${id}/chunks?offset=${offset}&limit=${limit}`),
  knowledgeStats: () => request<KnowledgeStats>("GET", "/api/knowledge/stats"),
  importDocument: async (file: File) => {
    const { apiBase, token } = runtime();
    let res: Response;
    try {
      res = await fetch(`${apiBase}/api/knowledge/documents?name=${enc(file.name)}`, {
        method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/octet-stream" },
        body: file,
      });
    } catch {
      throw new ApiError("Cannot reach the local backend. It may have stopped; try restarting the app.", null);
    }
    if (res.status === 409) {
      const data = await res.json();
      throw new DuplicateError(data.detail.message, data.detail.document);
    }
    if (!res.ok) {
      let detail = `${res.status} ${res.statusText}`;
      try {
        const data = await res.json();
        if (typeof data.detail === "string") detail = data.detail;
      } catch {
        /* non-JSON */
      }
      throw new ApiError(detail, res.status);
    }
    return (await res.json()) as KnowledgeDocument;
  },
  editDocument: (id: number, patch: { title?: string; category?: DocCategory }) =>
    request<KnowledgeDocument>("PATCH", `/api/knowledge/documents/${id}`, patch),
  retryDocument: (id: number) => request<KnowledgeDocument>("POST", `/api/knowledge/documents/${id}/retry`),
  deleteDocument: (id: number) => request<void>("DELETE", `/api/knowledge/documents/${id}`),
  documentFile: async (id: number) => (await raw("GET", `/api/knowledge/documents/${id}/file`)).blob(),
  searchKnowledge: (q: string, documentIds?: number[]) => {
    const p = new URLSearchParams({ q });
    documentIds?.forEach((d) => p.append("document_id", String(d)));
    return request<SearchHit[]>("GET", `/api/knowledge/search?${p}`);
  },
  reindexKnowledge: () => request<{ queued: boolean }>("POST", "/api/knowledge/reindex"),

  // Written documents
  writtenDocuments: () => request<GeneratedDocumentSummary[]>("GET", "/api/documents"),
  writtenDocument: (id: number) => request<GeneratedDocument>("GET", `/api/documents/${id}`),
  generateDocument: (body: { kind: DocKind; title?: string; instructions: string; document_ids: number[];
    include_sensitive: boolean }, onEvent: (e: WriterEvent) => void, signal: AbortSignal) =>
    stream<WriterEvent>("/api/documents/generate", body, onEvent, signal),
  saveWrittenDocument: (id: number, patch: { title?: string; content?: string }) =>
    request<GeneratedDocument>("PATCH", `/api/documents/${id}`, patch),
  deleteWrittenDocument: (id: number) => request<void>("DELETE", `/api/documents/${id}`),
  exportWrittenDocument: async (id: number, format: "docx" | "markdown") =>
    (await raw("GET", `/api/documents/${id}/export?format=${format}`)).blob(),

  // Tasks & reminders
  tasks: (view: TaskView = "open", f: { project_id?: number; goal_id?: number; q?: string; start?: string; end?: string } = {}) => {
    const p = new URLSearchParams({ view });
    Object.entries(f).forEach(([k, v]) => v !== undefined && v !== "" && p.set(k, String(v)));
    return request<Task[]>("GET", `/api/tasks?${p}`);
  },
  taskSummary: () => request<TaskSummary>("GET", "/api/tasks/summary"),
  parseTask: (text: string) => request<TaskPreview>("POST", "/api/tasks/parse", { text }),
  createTask: (t: NewTask) => request<Task>("POST", "/api/tasks", t),
  updateTask: (id: number, patch: Partial<Pick<Task, "title" | "notes" | "priority" | "status" | "due_date" | "due_time" |
    "recurrence" | "project_id" | "goal_id" | "estimate_minutes">>) => request<Task>("PATCH", `/api/tasks/${id}`, patch),
  completeTask: (id: number) => request<{ task: Task; next: Task | null }>("POST", `/api/tasks/${id}/complete`),
  reopenTask: (id: number) => request<Task>("POST", `/api/tasks/${id}/reopen`),
  deleteTask: (id: number) => request<void>("DELETE", `/api/tasks/${id}`),
  addReminder: (id: number, remind_at: string) => request<Task>("POST", `/api/tasks/${id}/reminders`, { remind_at }),
  reminders: () => request<{ upcoming: UpcomingReminder[]; attention: AttentionReminder[] }>("GET", "/api/reminders"),
  deleteReminder: (id: number) => request<void>("DELETE", `/api/reminders/${id}`),
  snoozeReminder: (id: number, by: { minutes: number } | { until: string }) =>
    request<unknown>("POST", `/api/reminders/${id}/snooze`, by),
  dismissReminder: (id: number) => request<void>("POST", `/api/reminders/${id}/dismiss`),
  resolveSuggestion: (convId: number, messageId: number, state: "created" | "dismissed", task_id?: number) =>
    request<{ suggested_task: SuggestedTask }>("POST", `/api/conversations/${convId}/messages/${messageId}/suggestion`,
      { state, task_id }),

  // Planning
  agenda: (period: PlanPeriod, date?: string) =>
    request<Agenda>("GET", `/api/planning?period=${period}${date ? `&date=${date}` : ""}`),
  savePlan: (period: PlanPeriod, date: string, patch: { focus?: string; content?: string }) =>
    request<Plan>("PATCH", `/api/planning?period=${period}&date=${date}`, patch),
  writePlan: (body: { period: PlanPeriod; date: string; focus: string }, onEvent: (e: PlanEvent) => void,
    signal: AbortSignal) => stream<PlanEvent>("/api/planning/write", body, onEvent, signal),

  // Projects & goals
  projects: (includeArchived = false) =>
    request<Project[]>("GET", `/api/projects${includeArchived ? "?include_archived=true" : ""}`),
  project: (id: number) => request<ProjectDetail>("GET", `/api/projects/${id}`),
  createProject: (p: Partial<Pick<Project, "description" | "priority" | "target_date">> & { name: string }) =>
    request<Project>("POST", "/api/projects", p),
  updateProject: (id: number, patch: Partial<Pick<Project, "name" | "description" | "status" | "priority" | "target_date">>) =>
    request<Project>("PATCH", `/api/projects/${id}`, patch),
  deleteProject: (id: number, deleteTasks = false) =>
    request<{ deleted_tasks: number }>("DELETE", `/api/projects/${id}${deleteTasks ? "?delete_tasks=true" : ""}`),
  goals: () => request<Goal[]>("GET", "/api/goals"),
  goal: (id: number) => request<GoalDetail>("GET", `/api/goals/${id}`),
  createGoal: (g: Partial<Pick<Goal, "notes" | "kind" | "target_value" | "unit" | "target_date" | "project_id">> & { title: string }) =>
    request<Goal>("POST", "/api/goals", g),
  updateGoal: (id: number, patch: Partial<Pick<Goal, "title" | "notes" | "kind" | "target_value" | "unit" | "target_date" |
    "status" | "project_id">>) => request<Goal>("PATCH", `/api/goals/${id}`, patch),
  recordGoalProgress: (id: number, body: { value?: number; add?: number; note?: string }) =>
    request<GoalDetail>("POST", `/api/goals/${id}/progress`, body),
  deleteGoal: (id: number) => request<void>("DELETE", `/api/goals/${id}`),

  // Models
  runtime: () => request<RuntimeInfo>("GET", "/api/runtime"),
  startRuntime: () => request<RuntimeInfo>("POST", "/api/runtime/start"),
  models: () => request<ModelsResponse>("GET", "/api/models"),
  catalog: () => request<{ total_ram_bytes: number; available_ram_bytes: number; models: CatalogEntry[] }>(
    "GET", "/api/models/catalog"),
  pulls: () => request<PullJob[]>("GET", "/api/models/pulls"),
  pullModel: (name: string) => request<PullJob>("POST", "/api/models/pulls", { name }),
  cancelPull: (name: string) => request<{ cancelled: boolean }>("DELETE", `/api/models/pulls/${name}`),
  unloadModel: (name: string) => request<{ unloaded: string }>("POST", `/api/models/unload/${name}`),
  deleteModel: (name: string) => request<{ deleted: string }>("DELETE", `/api/models/${name}`),

  // Agent Centre
  agentStatus: () => request<AgentStatus>("GET", "/api/agents/status"),
  agentTools: () => request<ToolInfo[]>("GET", "/api/agents/tools"),
  agentRuns: () => request<AgentRunSummary[]>("GET", "/api/agents"),
  agentRun: (id: number) => request<AgentRun>("GET", `/api/agents/${id}`),
  startAgent: (instruction: string) => request<AgentRun>("POST", "/api/agents", { instruction }),
  cancelAgent: (id: number) => request<AgentRun>("POST", `/api/agents/${id}/cancel`),
  deleteAgentRun: (id: number) => request<void>("DELETE", `/api/agents/${id}`),
  approvals: () => request<Approval[]>("GET", "/api/approvals"),
  decide: (id: number, decision: "approve" | "deny", always = false) =>
    request<Approval>("POST", `/api/approvals/${id}`, { decision, always }),
  roots: () => request<WorkspaceRoot[]>("GET", "/api/workspace/roots"),
  addRoot: (path: string, access: "read" | "readwrite") =>
    request<WorkspaceRoot>("POST", "/api/workspace/roots", { path, access }),
  updateRoot: (id: number, access: "read" | "readwrite") =>
    request<WorkspaceRoot>("PATCH", `/api/workspace/roots/${id}`, { access }),
  removeRoot: (id: number) => request<void>("DELETE", `/api/workspace/roots/${id}`),
  reveal: (path: string) => request<void>("POST", "/api/workspace/reveal", { path }),
  trustedApps: () => request<TrustedApp[]>("GET", "/api/apps/trusted"),
  untrustApp: (app: string) => request<void>("DELETE", `/api/apps/trusted/${enc(app)}`),
  openAccessibility: () => request<void>("POST", "/api/apps/accessibility/open"),

  // Developer Centre
  devTree: (path: string) =>
    request<{ path: string; root: string; root_access: string; entries: TreeEntry[] }>("GET", `/api/developer/tree?path=${enc(path)}`),
  devFile: (path: string) => request<DevFile>("GET", `/api/developer/file?path=${enc(path)}`),
  devAnalysis: (path: string) => request<ProjectAnalysis>("GET", `/api/developer/analysis?path=${enc(path)}`),
  devAsk: (body: { project: string; question: string; mode: DevMode; files: string[];
    history: { role: string; content: string }[] }, onEvent: (e: DevAskEvent) => void, signal: AbortSignal) =>
    stream<DevAskEvent>("/api/developer/ask", body, onEvent, signal),
  devPropose: (body: { project: string; file: string; instruction: string }, onEvent: (e: ProposeEvent) => void,
    signal: AbortSignal) => stream<ProposeEvent>("/api/developer/propose", body, onEvent, signal),
  devApply: (proposal_id: string) =>
    request<{ applied: boolean; path: string; backup: string }>("POST", "/api/developer/apply", { proposal_id }),
  devRun: (body: { language: "python" | "javascript"; code: string; project?: string | null; stdin?: string }) =>
    request<RunResult>("POST", "/api/developer/run", body),
};
