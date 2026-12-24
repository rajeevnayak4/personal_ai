import type { LucideIcon } from "lucide-react";
import {
  Bot, Brain, CodeXml, FileText, FolderKanban, Globe, LayoutDashboard, Library,
  ListChecks, MessageSquare, Mic, Settings,
} from "lucide-react";

export interface NavItem {
  path: string;
  label: string;
  icon: LucideIcon;
  description: string;
  /** Development phase in which the section becomes functional. */
  phase: number;
  /** What the section will do once built; shown on not-yet-built pages. */
  planned: string[];
}

export const CURRENT_PHASE = 6;

export const NAV_ITEMS: NavItem[] = [
  {
    path: "/", label: "Dashboard", icon: LayoutDashboard, phase: 1,
    description: "Your day at a glance.", planned: [],
  },
  {
    path: "/chat", label: "AI Chat", icon: MessageSquare, phase: 2,
    description: "Private conversations with a local AI model.",
    planned: [
      "Streaming answers from a local model via Ollama",
      "Multiple conversation threads with search and history",
      "Markdown, tables and code blocks",
      "Regenerate, copy, export, rename and delete",
    ],
  },
  {
    path: "/memory", label: "Memory Centre", icon: Brain, phase: 3,
    description: "What your assistant remembers about you.",
    planned: [
      "Personal, conversational and knowledge memory",
      "Source, timestamp, category and confidence on every memory",
      "Review, edit, confirm or delete anything stored",
      "Import and export",
    ],
  },
  {
    path: "/knowledge", label: "Knowledge Base", icon: Library, phase: 4,
    description: "Your documents, indexed and searchable.",
    planned: [
      "Import PDF, DOCX, XLSX, CSV, TXT, Markdown and code",
      "Semantic and keyword search",
      "Answers that cite the supporting document",
      "Duplicate detection and categorisation",
    ],
  },
  {
    path: "/agents", label: "Agent Centre", icon: Bot, phase: 6,
    description: "Multi-step tasks, planned and verified.",
    planned: [
      "Plans with per-step risk classification",
      "Routine steps run automatically; sensitive steps wait for approval",
      "Execution log of every completed and failed step",
    ],
  },
  {
    path: "/tasks", label: "Tasks", icon: ListChecks, phase: 5,
    description: "To-dos, reminders and planning.",
    planned: [
      "Natural-language tasks (\u201cremind me tomorrow at 9 AM\u2026\u201d)",
      "Recurring tasks and reminders with desktop notifications",
      "Daily, weekly and monthly planning",
    ],
  },
  {
    path: "/projects", label: "Projects", icon: FolderKanban, phase: 5,
    description: "Goals and projects with progress tracking.",
    planned: ["Projects with linked tasks", "Goal tracking and progress", "Priority management"],
  },
  {
    path: "/documents", label: "Documents", icon: FileText, phase: 4,
    description: "Write and generate documents from your own information.",
    planned: [
      "Resumes, cover letters, reports and emails",
      "Uses only facts you have stored, never invented ones",
      "Preview, edit and export",
    ],
  },
  {
    path: "/research", label: "Research", icon: Globe, phase: 7,
    description: "Optional internet research, off by default.",
    planned: [
      "Web search and article summaries with citations",
      "Clearly separated from local memory",
      "Never sends private data without your permission",
    ],
  },
  {
    path: "/developer", label: "Developer Centre", icon: CodeXml, phase: 6,
    description: "A coding assistant that understands your projects.",
    planned: [
      "Generate, explain, debug and refactor code",
      "Analyse existing codebases",
      "Run code in a restricted workspace",
    ],
  },
  {
    path: "/voice", label: "Voice Assistant", icon: Mic, phase: 7,
    description: "Talk to your assistant, processed on this Mac.",
    planned: ["Local speech-to-text and text-to-speech", "Hands-free conversation", "Optional wake word"],
  },
  {
    path: "/settings", label: "Settings", icon: Settings, phase: 1,
    description: "Profile, appearance, data and privacy.", planned: [],
  },
];

export function findNavItem(pathname: string): NavItem | undefined {
  return NAV_ITEMS.find((n) => n.path === pathname);
}
