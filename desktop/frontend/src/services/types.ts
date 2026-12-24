// Shapes returned by the backend API (backend/personal_ai/api/routes).

export type Theme = "light" | "dark" | "system";

export interface AppSettings {
  theme: Theme;
  accent_color: string;
  internet_research_enabled: boolean;
  chat_model: string | null;
  temperature: number;
  context_length: number;
  keep_alive_minutes: number;
  thinking_enabled: boolean;
  custom_instructions: string;
  ollama_autostart: boolean;
  memory_enabled: boolean;
  memory_auto_extract: boolean;
  embedding_model: string | null;
  knowledge_in_chat: boolean;
  notifications_enabled: boolean;
  default_reminder_time: string;
  date_order: "dmy" | "mdy";
  agent_model: string | null;
  perm_read: PermLevel;
  perm_write: PermLevel;
  perm_execute: PermLevel;
  perm_transmit: "ask" | "off";
  perm_control: "trust" | "ask" | "off";
  agent_save_memory: boolean;
}

export type PermLevel = "auto" | "ask" | "off";

export interface Profile {
  display_name: string;
  created_at: string;
  updated_at: string;
}

export interface ActivityEntry {
  id: number;
  timestamp: string;
  level: "debug" | "info" | "warning" | "error";
  category: string;
  action: string;
  detail: Record<string, unknown> | null;
}

export interface DashboardData {
  profile: Profile | null;
  recent_conversations: { id: number; title: string; updated_at: string }[];
  pending_tasks: { id: number; title: string; priority: Priority; due_date: string | null; due_at: string | null; status: string }[];
  upcoming_reminders: { id: number; title: string; remind_at: string; task_id: number | null }[];
  recent_documents: { id: number; title: string; status: string; created_at: string }[];
  recent_agent_activity: { id: number; instruction: string; status: string; created_at: string }[];
  recent_activity: ActivityEntry[];
  memories: { total: number; awaiting_review: number };
}

export interface SystemStatus {
  os: { name: string; version: string; arch: string };
  cpu: { model: string; physical_cores: number; logical_cores: number; percent: number };
  memory: { total_bytes: number; available_bytes: number; percent: number };
  disk: { total_bytes: number; free_bytes: number; percent: number };
  backend: { python: string; rss_bytes: number };
  ollama: { reachable: boolean; version: string | null; url: string };
}

export interface DatabaseHealth {
  ok: boolean;
  integrity: string;
  schema_version: number;
  size_bytes: number;
  path: string;
  row_counts: Record<string, number>;
}

export interface Backup {
  filename: string;
  path: string;
  size_bytes: number;
  created_at: string;
}

export interface Attachment {
  id: string;
  name: string;
  kind: "image" | "text";
  mime: string;
  size: number;
  file: string;
}

export interface Message {
  id: number;
  conversation_id: number;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  model: string | null;
  created_at: string;
  metadata: {
    attachments?: Attachment[];
    thinking?: string;
    stopped?: boolean;
    suggested_task?: SuggestedTask;
    interrupted?: boolean;
    error?: string;
    tokens_per_second?: number;
    memories_used?: { id: number; content: string; status: MemoryStatus; category: MemoryCategory }[];
    sources?: Source[];
  };
}

export interface Source {
  n: number;
  chunk_id: number;
  document_id: number;
  title: string;
  location: string | null;
  page: number | null;
  score: number | null;
  excerpt: string;
  cited?: boolean;
}

export interface ConversationSummary {
  id: number;
  title: string;
  model: string | null;
  updated_at: string;
  created_at: string;
  message_count: number;
  snippet?: string | null;
}

export interface Conversation extends ConversationSummary {
  summary: string | null;
  messages: Message[];
  generating: boolean;
  documents?: FocusDocument[];
}

export interface FocusDocument {
  id: number;
  title: string;
  file_type: string;
}

export type DocCategory =
  | "personal" | "work" | "study" | "finance" | "health" | "legal" | "technical" | "reference" | "other";

export interface KnowledgeDocument {
  id: number;
  title: string;
  original_name: string | null;
  file_type: string | null;
  mime_type: string | null;
  size_bytes: number;
  category: DocCategory | null;
  category_source: "auto" | "user" | null;
  summary: string | null;
  status: "pending" | "indexing" | "indexed" | "failed";
  error: string | null;
  page_count: number | null;
  char_count: number | null;
  chunk_count: number;
  embedded_chunks: number;
  near_duplicate_of: number | null;
  near_duplicate_score: number | null;
  created_at: string;
  updated_at: string;
}

export interface KnowledgeDocumentDetail extends KnowledgeDocument {
  near_duplicate: { id: number; title: string } | null;
  conversations: { id: number; title: string }[];
}

export interface Chunk {
  id: number;
  document_id: number;
  chunk_index: number;
  content: string;
  page: number | null;
  location: string | null;
}

export interface SearchHit extends Chunk {
  title: string;
  file_type: string | null;
  score: number | null;
  match: "meaning" | "keywords" | "meaning + keywords";
}

export interface KnowledgeStats {
  documents: number;
  bytes: number;
  chunks: number;
  by_status: Record<KnowledgeDocument["status"], number>;
  by_category: Record<string, number>;
  index: { configured_model: string | null; model_installed: boolean; embedded: number; chunks: number };
  queued: { document_id?: number }[];
  settings: { knowledge_in_chat: boolean };
}

export type DocKind = "resume" | "cover_letter" | "report" | "email" | "other";

export interface GeneratedDocumentSummary {
  id: number;
  kind: DocKind;
  title: string;
  model: string | null;
  created_at: string;
  updated_at: string;
  chars: number;
}

export interface GeneratedDocument extends GeneratedDocumentSummary {
  instructions: string;
  content: string;
  sources: {
    memories?: { id: number; content: string }[];
    passages?: { n: number; chunk_id: number; document_id: number; title: string; location: string | null }[];
    document_ids?: number[];
    include_sensitive?: boolean;
  };
  placeholders: string[];
  unverified: string[];
  unsupported: string[];
}

export type WriterEvent =
  | { type: "start"; model: string; facts: number; passages: number }
  | { type: "token"; content: string }
  | { type: "done"; document: GeneratedDocument }
  | { type: "error"; detail: string };

export interface RuntimeInfo {
  reachable: boolean;
  version: string | null;
  url: string;
  installed: boolean;
  binary: string | null;
  managed_by_app: boolean;
}

export type Fit = "good" | "heavy" | "too_large";

export interface InstalledModel {
  name: string;
  size_bytes: number;
  parameter_size: string | null;
  quantization: string | null;
  family: string | null;
  modified_at: string | null;
  capabilities: string[];
  loaded: boolean;
  loaded_bytes: number | null;
  est_ram_gb: number;
  fit: Fit;
}

export interface ModelsResponse {
  runtime: RuntimeInfo;
  installed: InstalledModel[];
  running: { name: string; size_bytes: number; expires_at: string | null }[];
  default_model: string | null;
}

export interface CatalogEntry {
  name: string;
  role: "chat" | "coding" | "vision" | "embedding";
  download_gb: number;
  summary: string;
  vision: boolean;
  est_ram_gb: number;
  fit: Fit;
  installed: boolean;
  recommended: boolean;
}

export interface PullJob {
  model: string;
  state: "running" | "done" | "failed" | "cancelled";
  status: string;
  completed: number;
  total: number;
  error: string | null;
}

export type StreamEvent =
  | { type: "start"; model: string; user_message?: Message; replaced_message_ids?: number[] }
  | { type: "thinking"; content: string }
  | { type: "token"; content: string }
  | { type: "done"; message: Message }
  | { type: "title"; title: string }
  | { type: "error"; detail: string; message?: Message };

export type MemoryCategory = "personal" | "conversational" | "knowledge";
export type MemoryStatus = "confirmed" | "unconfirmed" | "outdated";

export interface Memory {
  id: number;
  category: MemoryCategory;
  content: string;
  source: string;
  confidence: number;
  status: MemoryStatus;
  supersedes_id: number | null;
  supersedes_content?: string | null;
  is_sensitive: boolean;
  topic: string | null;
  source_conversation_id: number | null;
  source_message_id: number | null;
  event_date: string | null;
  last_used_at: string | null;
  use_count: number;
  created_at: string;
  updated_at: string;
  score?: number | null;
  match?: string;
}

export interface MemoryDetail extends Memory {
  related: (Memory & { relation: "related" | "supersedes"; direction: "in" | "out" })[];
  history: Memory[];
  replaced_by: Memory[];
}

export interface MemoryStats {
  by_category: Record<MemoryCategory, number>;
  by_status: Record<MemoryStatus, number>;
  total: number;
  index: { configured_model: string | null; model_installed: boolean; indexed: number; total: number };
  worker: { queued: number; running: { kind: string; conversation_id: number | null } | null;
    last: Record<string, unknown> | null };
}

// ---- Phase 5: tasks, reminders, projects, goals, planning ----
export type Priority = "none" | "low" | "medium" | "high";
export type TaskStatus = "todo" | "in_progress" | "done" | "cancelled";
export type TaskView = "open" | "today" | "upcoming" | "someday" | "done" | "all";

export interface TaskReminder {
  id: number;
  remind_at: string;
  delivered: boolean;
  dismissed: boolean;
  fired_at: string | null;
}

export interface Task {
  id: number;
  title: string;
  notes: string | null;
  status: TaskStatus;
  priority: Priority;
  due_date: string | null;
  due_at: string | null;
  due_time: string | null;
  recurrence: string | null;
  recurrence_text: string | null;
  project_id: number | null;
  project_name: string | null;
  goal_id: number | null;
  goal_title: string | null;
  estimate_minutes: number | null;
  source: string;
  previous_id: number | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  reminders: TaskReminder[];
  overdue: boolean;
  score: number;
}

/** What a typed task would become; `task` goes to createTask unchanged. */
export interface TaskDraft {
  title: string;
  priority: Priority;
  due_date: string | null;
  due_time: string | null;
  recurrence: string | null;
  estimate_minutes: number | null;
  project_id: number | null;
}

export interface TaskPreview {
  task: TaskDraft;
  reminders: string[];
  recurrence_text: string | null;
  project: { id: number | null; name: string; new: boolean } | null;
  matched: { text: string; meaning: string }[];
  warnings: string[];
  intent: "task" | "reminder";
}

export interface SuggestedTask extends TaskPreview {
  state: "offered" | "created" | "dismissed";
  task_id?: number | null;
}

export interface NewTask extends Partial<TaskDraft> {
  title: string;
  notes?: string | null;
  goal_id?: number | null;
  reminders?: string[];
  remind_at_due?: boolean;
  new_project?: string | null;
  source?: "manual" | "typed" | "chat";
}

export interface AttentionReminder {
  id: number;
  remind_at: string;
  fired_at: string | null;
  task_id: number;
  title: string;
  due_date: string | null;
  due_at: string | null;
  priority: Priority;
}

export interface UpcomingReminder {
  id: number;
  remind_at: string;
  task_id: number;
  title: string;
}

export interface TaskSummary {
  today: number;
  overdue: number;
  next_up: Task[];
  attention: AttentionReminder[];
  upcoming_reminders: UpcomingReminder[];
  timezone: string;
}

export interface Progress {
  total: number;
  done: number;
  open: number;
  overdue: number;
  next_due: string | null;
  percent: number;
}

export type ProjectStatus = "active" | "paused" | "completed" | "archived";

export interface Project {
  id: number;
  name: string;
  description: string | null;
  status: ProjectStatus;
  priority: Priority;
  target_date: string | null;
  created_at: string;
  updated_at: string;
  progress: Progress;
  goal_count?: number;
}

export interface ProjectDetail extends Project {
  tasks: Task[];
  goals: Goal[];
}

export type GoalStatus = "active" | "achieved" | "abandoned";

export interface Goal {
  id: number;
  title: string;
  notes: string | null;
  kind: "tasks" | "numeric";
  target_value: number | null;
  current_value: number;
  unit: string | null;
  target_date: string | null;
  status: GoalStatus;
  project_id: number | null;
  project_name: string | null;
  created_at: string;
  updated_at: string;
  progress: Partial<Progress> & { percent: number; current?: number; target?: number };
  reached: boolean;
}

export interface GoalDetail extends Goal {
  history: { id: number; value: number; note: string | null; created_at: string }[];
  tasks: Task[];
}

export type PlanPeriod = "day" | "week" | "month";

export interface Plan {
  id: number;
  period: PlanPeriod;
  start_date: string;
  focus: string | null;
  content: string | null;
  model: string | null;
  created_at: string;
  updated_at: string;
}

export interface Agenda {
  period: PlanPeriod;
  start: string;
  end: string;
  today: string;
  days: { date: string; tasks: Task[] }[];
  overdue: Task[];
  unscheduled: Task[];
  completed: { id: number; title: string; completed_at: string; project_id: number | null }[];
  goals_due: Goal[];
  projects_due: Project[];
  stats: { open: number; done: number; completed_in_period: number; overdue: number; estimated_minutes: number };
  plan: Plan | null;
}

export type PlanEvent =
  | { type: "start"; model: string; tasks: number }
  | { type: "token"; content: string }
  | { type: "done"; plan: Plan }
  | { type: "error"; detail: string };

// ---- Phase 6: agents, permissions, developer centre ------------------------------
export type Risk = "routine" | "sensitive" | "dangerous" | "blocked";
export type Capability = "read" | "write" | "execute" | "transmit" | "control" | "none";
export type RunStatus = "planning" | "running" | "awaiting_approval" | "succeeded" | "partial" | "failed" | "cancelled";
export type StepStatus = "pending" | "awaiting_approval" | "running" | "done" | "failed" | "skipped" | "denied" | "blocked";

export interface Changed { path: string; action: string; backup?: string | null }

export interface AgentStep {
  id: number;
  position: number;
  round: number;
  tool: string;
  args: Record<string, unknown>;
  why: string | null;
  capability: Capability | null;
  risk: Risk | null;
  risk_reason: string | null;
  status: StepStatus;
  output: ({ text?: string; changed?: Changed[] } & Record<string, unknown>) | null;
  error: string | null;
  verified: boolean | null;
  verify_note: string | null;
  attempts: number;
  started_at: string | null;
  finished_at: string | null;
}

export interface Approval {
  id: number;
  execution_id: number | null;
  step_id: number | null;
  action: string;
  risk_level: Risk;
  reason: string | null;
  detail: { tool?: string; args?: Record<string, unknown>; why?: string; capability?: Capability;
    trust_app?: string | null; position?: number } & Record<string, unknown>;
  status: "pending" | "approved" | "denied" | "expired";
  decided_at: string | null;
  created_at: string;
  instruction?: string;
}

export interface AgentRunSummary {
  id: number;
  instruction: string;
  goal: string | null;
  status: RunStatus;
  model: string | null;
  summary: string | null;
  created_at: string;
  finished_at: string | null;
  steps: number;
  done: number;
  waiting: number;
}

export interface AgentRun extends Omit<AgentRunSummary, "steps" | "done" | "waiting"> {
  error: string | null;
  rounds: number;
  memory_id: number | null;
  started_at: string | null;
  result: { counts?: Record<string, number>; changed?: Changed[]; then?: string } | null;
  steps: AgentStep[];
  approvals: Approval[];
  active: boolean;
}

export interface AgentStatus {
  model: string | null;
  preferred_model: string | null;
  using_preferred: boolean;
  model_error: string | null;
  sandbox: boolean;
  accessibility: boolean;
  workspace: string;
  current: number | null;
  permissions: Record<"read" | "write" | "execute" | "transmit" | "control", string>;
  pending_approvals: number;
}

export interface ToolInfo { name: string; summary: string; params: Record<string, unknown> }

export interface WorkspaceRoot {
  id: number;
  path: string;
  label: string | null;
  access: "read" | "readwrite";
  builtin: boolean;
  exists: boolean;
  created_at: string;
}

export interface TrustedApp { app: string; label: string | null; created_at: string }

export interface TreeEntry { name: string; path: string; type: "file" | "folder"; size?: number; language?: string | null }

export interface ProjectAnalysis {
  path: string;
  name: string;
  files: number;
  languages: Record<string, number>;
  lines: Record<string, number>;
  manifests: string[];
  frameworks: string[];
  dependencies: Record<string, string[]>;
  readme: string | null;
  entry_points: string[];
  largest_files: { path: string; lines: number }[];
  test_files: number;
  git: { branch: string; changed_files: number; recent_commits: string[] } | null;
}

export interface DevFile {
  path: string;
  relative: string;
  language: string | null;
  content: string;
  size: number;
  writable: boolean;
  sha256: string;
}

export type DevMode = "question" | "explain" | "debug" | "refactor" | "generate" | "review" | "sql" | "git";

export type DevAskEvent =
  | { type: "context"; files: string[]; auto: boolean; model: string }
  | { type: "token"; content: string }
  | { type: "error"; detail: string }
  | { type: "done" };

export interface Proposal { id: string; file: string; diff: string; added: number; removed: number; shrunk: boolean }

export type ProposeEvent =
  | { type: "start"; file: string; model: string }
  | { type: "token"; content: string }
  | { type: "error"; detail: string }
  | { type: "done"; proposal: Proposal };

export interface RunResult {
  exit_code: number | null;
  stdout: string;
  stderr: string;
  seconds: number;
  timed_out: boolean;
  truncated: boolean;
  run_dir: string;
  files: string[];
}
