export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let n = bytes;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(n >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}

export function formatDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function relativeTime(iso: string, now = Date.now()): string {
  const diff = (now - new Date(iso).getTime()) / 1000;
  if (!Number.isFinite(diff)) return iso;
  if (diff < 45) return "just now";
  if (diff < 3600) return `${Math.round(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)} h ago`;
  return formatDateTime(iso);
}

export function greeting(date = new Date()): string {
  const h = date.getHours();
  if (h < 5) return "Good evening";
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

/** Human-readable label for an activity log entry. */
export function describeActivity(category: string, action: string): string {
  const known: Record<string, string> = {
    "system.backend_started": "Backend started",
    "database.migrations_applied": "Database schema updated",
    "database.backup_created": "Database backup created",
    "database.backup_failed": "Database backup failed",
    "profile.created": "Profile created",
    "profile.updated": "Profile updated",
    "settings.changed": "Settings changed",
    "chat.conversation_deleted": "Conversation deleted",
    "ai.runtime_started": "Ollama started",
    "ai.model_download_started": "Model download started",
    "ai.model_downloaded": "Model downloaded",
    "ai.model_download_failed": "Model download failed",
    "ai.model_deleted": "Model deleted",
    "memory.learned": "Learned new memories",
    "knowledge.document_imported": "Document imported",
    "knowledge.document_deleted": "Document deleted",
    "documents.generated": "Document written",
    "documents.exported": "Document exported",
    "documents.deleted": "Written document deleted",
    "memory.added": "Memory added",
    "memory.edited": "Memory edited",
    "memory.confirmed": "Memory confirmed",
    "memory.marked_outdated": "Memory marked outdated",
    "memory.restored": "Memory restored",
    "memory.deleted": "Memory deleted",
    "memory.exported": "Memories exported",
    "memory.imported": "Memories imported",
    "tasks.task_created": "Task added",
    "tasks.task_completed": "Task completed",
    "tasks.task_deleted": "Task deleted",
    "tasks.reminders_fired": "Reminder went off",
    "projects.project_created": "Project created",
    "projects.project_deleted": "Project deleted",
    "projects.goal_created": "Goal set",
    "projects.goal_achieved": "Goal achieved",
    "agents.run_started": "Agent task started",
    "agents.run_finished": "Agent task finished",
    "agents.step_approved": "Agent step approved",
    "agents.step_denied": "Agent step declined",
    "agents.app_trusted": "App trusted for the agent",
    "agents.app_untrusted": "App trust removed",
    "agents.folder_approved": "Folder approved",
    "agents.folder_removed": "Folder removed",
    "developer.change_applied": "Code change applied",
  };
  return known[`${category}.${action}`] ?? `${category}: ${action.replace(/_/g, " ")}`;
}

// ---- dates (tasks) ----
/** yyyy-mm-dd for a local Date. */
export function isoDay(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Parses yyyy-mm-dd as a local date (not UTC midnight). */
export function parseDay(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function addDays(iso: string, n: number): string {
  const d = parseDay(iso);
  d.setDate(d.getDate() + n);
  return isoDay(d);
}

/** "Today", "Tomorrow", "Yesterday", "Fri 12 Mar" (with the year when it isn't this year). */
export function dayLabel(iso: string, today = isoDay(new Date())): string {
  if (iso === today) return "Today";
  if (iso === addDays(today, 1)) return "Tomorrow";
  if (iso === addDays(today, -1)) return "Yesterday";
  const d = parseDay(iso);
  const sameYear = d.getFullYear() === parseDay(today).getFullYear();
  return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", ...(sameYear ? {} : { year: "numeric" }) });
}

/** "9:00 am" from "09:00". */
export function timeLabel(hhmm: string): string {
  const [h, m] = hhmm.split(":").map(Number);
  return new Date(2000, 0, 1, h, m).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

export function dueLabel(t: { due_date: string | null; due_time: string | null }, today?: string): string | null {
  if (!t.due_date) return null;
  return `${dayLabel(t.due_date, today)}${t.due_time ? `, ${timeLabel(t.due_time)}` : ""}`;
}

/** Local "yyyy-mm-ddThh:mm" for <input type="datetime-local"> from an ISO instant. */
export function toLocalInput(iso: string): string {
  const d = new Date(iso);
  return `${isoDay(d)}T${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

export function minutesLabel(min: number): string {
  if (min < 60) return `${min} min`;
  const h = Math.floor(min / 60);
  const m = min % 60;
  return m ? `${h} h ${m} min` : `${h} h`;
}
