# Architecture

## Overview

```
┌──────────────────────── Electron app ────────────────────────┐
│ Main process (desktop/electron/main.cjs)                     │
│  • starts the Python backend on a free 127.0.0.1 port        │
│  • generates a random API token for each launch              │
│  • stops the backend on quit                                 │
│        │ IPC (token + address, sent only to app frames)      │
│ Renderer: React + TypeScript (desktop/frontend/src)          │
│  • sandboxed, no Node APIs, context isolation, CSP           │
└────────┼─────────────────────────────────────────────────────┘
         │ HTTP on loopback, Authorization: Bearer <token>
┌────────▼──────────── Backend: FastAPI (Python 3.12) ─────────┐
│ security/  token check, trusted-host check (anti-rebinding)  │
│ api/       routes: health, system, profile, settings,        │
│            dashboard, database, activity                     │
│ core/      settings, profile, activity log, system info      │
│ database/  SQLite connection, migrations, health, backups    │
└────────┼─────────────────────────────────────────────────────┘
         ▼
~/Library/Application Support/PersonalAI/   (mode 0700)
   personal_ai.db (0600) · backups/ · logs/ · documents/
```

## Local AI (Phase 2)

```
backend/personal_ai/
  ai_engine/
    base.py        AIProvider interface (the only thing the app depends on)
    ollama.py      Ollama implementation; loopback only; refuses cloud models
    runtime.py     starts/stops `ollama serve` (OLLAMA_NO_CLOUD=1, 127.0.0.1)
    catalog.py     curated models + RAM-based fit ("good" / "heavy" / "too_large")
    pulls.py       background downloads with progress
  conversations/
    repository.py  conversations/messages, full-text search (FTS5)
    context.py     system prompt + history trimmed to the context window
    attachments.py images and text/code files, stored on disk
    service.py     model choice, streaming, stop, regenerate, titles, summaries
```

- **Streaming:** `POST /api/conversations/{id}/messages` answers with server-sent events (`start`, `thinking`, `token`, `done`, `title`, `error`). The renderer keeps each stream in a module-level store, so a reply keeps generating while you switch conversations.
- **Partial replies are saved:** if generation stops early (Stop button, error or disconnect), the text so far is saved and marked `stopped` or `interrupted`. A reply is never presented as complete when it wasn't.
- **Memory use:** before generating, the backend unloads any other chat model, so only one is ever loaded. Embedding models stay loaded. Ollama unloads idle models after the keep-alive time set in Settings.
- **Privacy:**
  - Ollama is started with `OLLAMA_NO_CLOUD=1`, and `~/.ollama/server.json` sets `disable_ollama_cloud`.
  - The provider refuses `-cloud` model names, both when chatting and when downloading.
  - The provider only accepts a loopback URL.
- **Adding another engine:** subclass `AIProvider` and pass it to `create_app(provider=...)`. Nothing else changes. The tests use a scripted provider (`tests/fakes.py`) this way.

## Memory (Phase 3)

- **Storage.**
  - Migration `0003_memory.sql` extends `memories` with these columns:
    - topic
    - source conversation and source message (`ON DELETE SET NULL`, so memories outlive their chats)
    - event date
    - use count
  - It also adds `memory_links` for related and supersedes links, and `memories_fts` for keyword search.
  - Embeddings are stored as normalised float32 blobs in `memory_embeddings`. A trigger marks them stale whenever the content changes.
- **Statuses.**
  - `unconfirmed`: anything learned or proposed.
  - `confirmed`: added or edited by the user, or confirmed by them.
  - `outdated`: kept as history and never used.
  - An update is stored as a new unconfirmed memory with `supersedes_id`. The old memory becomes outdated only when the user confirms the new one.
- **Extraction** (`memory/extraction.py`, `memory/worker.py`).
  - **When it runs.** A background worker runs only while chat is idle. It handles one message at a time and uses the current chat model with JSON-schema output.
  - **Why the model is not trusted.** In testing, the 3B model invented facts and stored a password despite instructions.
  - **Checks that do not depend on the model** (`memory/safety.py`):
    - a pre-filter that skips messages with no first-person statements
    - a secret detector
    - a *grounding* check: at least 60% of the memory's words must appear in the user's own message
    - topic → category mapping
    - confidence capped at 0.9
    - a rule-based sensitivity check
- **Deduplication and updates** (`memory/service.py`). These use cosine similarity on `nomic-embed-text` vectors. The thresholds were measured with the real model:

  | Threshold | Similarity | Additional rule |
  |---|---|---|
  | Duplicate | ≥ 0.93 | Numbers, dates and names must also match, because "14 March" and "2 April" versions of a sentence scored 0.999. |
  | Possible update | ≥ 0.75 | Within 0.72 if the topic is the same. The model then decides whether it is an update. |
  | Related link | ≥ 0.74 | — |
  | Relevant to a question | ≥ 0.60 | — |

  Without the embedding model, the service falls back to exact-match deduplication and keyword search.
- **Retrieval before answering** (`MemoryService.for_chat`).
  - Preferences and instructions are always included.
  - Other memories are added by hybrid relevance (vector plus FTS).
  - Unconfirmed sensitive memories and outdated memories are excluded.
  - Unconfirmed memories are labelled as uncertain in the system prompt.
  - The memories used are saved in the message's `metadata.memories_used` and shown in the UI.
- **API.** `/api/memories` provides list and search, stats, topics, CRUD, confirm, outdated, restore, export, import, reindex and learn.

## Knowledge Base and Documents (Phase 4)

- **Storage.**
  - Migration `0004_knowledge.sql` extends `knowledge_documents` with original name, type, page, character and chunk counts, error, category source (`auto` or `user`), a MinHash fingerprint and a near-duplicate link.
  - `document_chunks` gets a `location` column ("page 3", "Sheet1, rows 2–41", a heading). It also gets a `chunks_fts` index and a trigger that deletes a chunk's vectors along with the chunk.
  - New tables: `conversation_documents` (focused chats) and `generated_documents`.
  - Files are stored under `documents/<sha[:2]>/` with mode 0600, and SHA-256 is unique, so identical files are refused.
- **Import pipeline** (`knowledge/`). Each step runs as a background-worker job, the same single queue as memory learning, and long jobs call `pause()` between batches so chat goes first:
  1. `extract.py` extracts text: pypdf per page, python-docx by heading (including tables), openpyxl and csv by sheet in blocks of 40 rows with headers repeated, Markdown by heading, code kept verbatim. Scanned, encrypted and old Office files fail with a reason.
  2. `chunking.py` splits the text into passages of about 1,000 characters with 150 characters of overlap, never crossing a page or section.
  3. Vectors are computed with `nomic-embed-text` in batches of 16. Measured speed is about 4.3 passages per second.
  4. The chat model assigns a category and writes a summary using JSON-schema output. It never overwrites a category the user set.
- **Near-duplicates.** These are detected with a MinHash over word 5-grams (64 hashes). The detection threshold is an estimated Jaccard similarity of 0.8 or more.
- **Retrieval for chat** (`KnowledgeService.for_chat`). The query is the latest user message, plus the previous one when the latest is a short follow-up. Up to 4 passages (4,500 characters) go into the system prompt, numbered.

  | Mode | Passage kept when |
  |---|---|
  | Ordinary chat | cosine ≥ 0.58, or ≥ 0.52 if keywords also match |
  | Focused chat | the best passages of the focused documents (≥ 0.40), falling back to keywords, then the start of the document |

  - The thresholds were measured with `nomic-embed-text`: relevant questions scored 0.52–0.84 (median 0.67), unrelated questions scored at most 0.52, and the worst cross-document pair scored 0.59.
  - A citation reminder is appended to the question the model sees, because the 3B model ignored the same instruction in the system prompt.
  - Saved replies record `metadata.sources`, each with `cited` (whether the reply used `[n]`).
- **Document writer** (`knowledge/generation.py`).
  - **Inputs:** confirmed memories only (all personal ones for resumes, letters and emails, plus any relevant by meaning), passages from the selected documents, and the instructions. Sensitive memories are excluded unless the user opts in.
  - **Generation:** context length of at least 8,192 tokens and temperature of at most 0.5.
  - **Checks after writing, without the model:**
    - `unverified_details`: numbers, and capitalised names, that appear in no source.
    - `unsupported_statements`: sentences where fewer than 40% of the content words appear in the sources.
  - **Export:** Word through python-docx (headings, lists, bold and italic, tables). PDF through Electron `printToPDF`, in a hidden window with JavaScript disabled and every non-`data:` request blocked.

## Productivity (Phase 5)

- **Storage.**
  - Migration `0005_productivity.sql` creates three tables: `goals`, `goal_progress` and `notifications`.
  - It adds three columns to `tasks`: `due_date` (the local day), `goal_id` and `estimate_minutes`. It also adds `source` and `previous_id` (the occurrence this one follows).
  - `reminders` gains `fired_at` and `dismissed`, and `projects` gains `priority` and `target_date`.
  - It also creates `plans`, one row per period and start date.
- **Time** (`core/clock.py`).
  - Instants are stored in UTC (`…Z`).
  - Days and times are interpreted in the Mac's named time zone, read from the `/etc/localtime` link. `PAI_TZ` overrides it in tests.
  - Repeats are computed in local time, so 9 am stays 9 am across daylight-saving changes.
- **Parsing** (`productivity/parser.py`) uses rules, not the model.
  - It returns the parsed fields, the text pieces it matched and what each was read as, and warnings for every assumption.
  - `tasks.preview` turns the result into a payload that `POST /api/tasks` accepts unchanged.
- **Repeats** (`productivity/recurrence.py`).
  - Repeats use a validated subset of RRULE: DAILY, WEEKLY, MONTHLY or YEARLY with INTERVAL, BYDAY and BYMONTHDAY, evaluated with python-dateutil.
  - Completing a task creates the next occurrence. That is the first occurrence after the due date or, if that has already passed, the next one still ahead.
- **Reminders** (`productivity/reminders.py`).
  - A scheduler thread checks every 5 s. `GET /api/notifications/pending` also checks.
  - Each due reminder becomes a single `notifications` row. A reminder for a finished task is dropped, and one more than 10 minutes late is labelled missed.
  - Electron polls every 10 s over loopback with the token and shows a native `Notification`. It then marks the notifications shown.
  - Clicking a notification sends `pai:navigate` to the renderer. The preload exposes it as `onNavigate`, which accepts in-app paths only.
- **Planning** (`productivity/planning.py`).
  - `agenda()` gathers tasks for the period by day, plus overdue tasks, undated important tasks, completed tasks, and goals and projects due.
  - `PlanWriter` sends that list to the chat model with the rule "use only the listed tasks" (temperature at most 0.4) and saves the result in `plans`.
  - Plan writing counts as chat activity (`chat.writing`), so background jobs wait for it.
- **Chat.**
  - `CHAT_INTENT` ("remind me", "add a task"…) attaches `metadata.suggested_task` to the reply. The system prompt tells the model it can't create tasks itself and must not claim it did.
  - The user presses Create, and `POST …/messages/{id}/suggestion` records the outcome.
  - Messages with schedule words add the next 7 days of tasks (`agenda_text`) to the system prompt.

## Agents and automation (Phase 6)

- **Storage.** Migration `0006_agents.sql` creates four tables:
  - `workspace_roots`: approved folders with `read` or `readwrite` access. The built-in Workspace root can't be removed or made read-only.
  - `agent_executions` and `agent_steps`: one row per step, holding the tool, arguments, capability, risk and reason, status, output, verification and attempts.
  - `approval_requests`: also records Developer Centre applies, as approved by the user.
  - `app_trust`.
- **Permissions** (`permissions/policy.py`).
  - Every path is resolved with `realpath` (relative paths go under the Workspace) before it is judged, so `..` and symlinks can't escape.
  - Each action is classified by capability (read, write, execute, transmit, control) and risk (routine, sensitive, dangerous, blocked).
  - Always blocked: the data dir, `~/.ssh`/`.gnupg`/keychains and similar, secret file names, system folders, and writes to the app's own code.
  - The user's levels (`perm_*` settings) are applied last and can only tighten.
- **Sandbox** (`automation/sandbox.py`). Code and commands run under `sandbox-exec` with:
  - a generated profile: no network; no reading under HOME except approved roots and runtimes; writes only to the step's run folder (plus read-write roots for approved commands)
  - CPU and file-size limits, a timeout that kills the process group, a minimal environment, and HOME set to the run folder.
- **Commands.**
  - Commands are split with `shlex` and never go through a shell. Pipes and `$(…)` are refused.
  - Shells, interpreters with `-c`, `sudo`, `osascript`, `defaults`, `launchctl`, `kill` and others are blocked.
  - Read-only programs and Git subcommands are routine. Network programs are sensitive transmissions. Anything else asks.
- **Desktop control** (`automation/desktop.py`).
  - AppleScript/JXA through `osascript`. App windows are read and clicked through System Events (Accessibility); password fields are never read or typed into.
  - `assess_app` blocks terminals, password managers, script tools and this app. It always asks for System Settings, App Store and code editors, and for critical words or keys (send, delete, buy, Return in messaging apps).
  - Otherwise an app is routine only if trusted (`app_trust`) and `perm_control` is `trust`.
- **Tools** (`automation/tools.py`, 37). Each declares parameters, an `assess` function, `run`, an optional `verify`, and whether it is safe to retry.
- **Agent loop** (`agents/service.py`). One background thread runs one execution at a time.
  1. **Plan:** the agent model (falling back to the chat model) gets the tool list, approved folders, confirmed non-sensitive memories and the time, and returns JSON-schema output `{goal, steps[], then}`. Unknown tools and bad arguments become blocked steps.
  2. **Execute:** for each step, `{{step N}}` is filled from earlier outputs (a missing dependency skips the step) and the step is re-assessed at run time.
  3. **Routine** steps run; retry-safe tools retry once on I/O errors. Anything else creates an approval request and notification, and the execution pauses until `POST /api/approvals/{id}`.
  4. **Verify** each result.
  5. **`then: plan_again`** (at most 3 rounds) re-plans with the results so far.
  6. **Finish:** a deterministic summary and status (succeeded, partial or failed), plus an unconfirmed memory. Executions interrupted by quitting are marked failed on the next start, never resumed silently.
- **Developer Centre** (`developer/assistant.py`, `api/routes/developer.py`).
  - Reading is limited to approved roots. `codebase.analyse` is deterministic.
  - Answers stream from the agent model, with relevant files (keyword-ranked) shown with line numbers.
  - Edits are proposals: the full new file, a unified diff and the base SHA-256. Apply checks read-write access and an unchanged hash, backs up the old file, and writes atomically.

## Decisions

| Area | Choice | Why |
|---|---|---|
| Desktop | Electron 45, sandboxed renderer | The stack you asked for. The sandbox keeps the UI from touching the OS directly. |
| Frontend | React 19, TypeScript, Vite, react-router (hash routing) | Hash routing works when the app is loaded from `file://`. |
| Styling | Plain CSS with variables | Light/dark themes and the accent colour switch at runtime without a CSS framework. |
| Backend | FastAPI + uvicorn, Python 3.12 | See COMPATIBILITY_REPORT.md for the 3.12 pin. |
| Database | SQLite (WAL, foreign keys on), forward-only numbered SQL migrations | One local file, simple backups. |
| Vector search (Phase 3–4) | Embeddings from Ollama, stored as float32 BLOBs in `embeddings`, cosine search in Python (sqlite-vec if needed at scale) | No PyTorch dependency. |
| Files | Kept on disk in `documents/`. The database stores paths and hashes. | Avoids large blobs in the database. |

## Security baseline (Phase 1)

- The backend refuses to bind to anything except loopback.
- Every endpoint except `/api/health` needs the per-launch bearer token.
- The trusted-host check blocks DNS-rebinding requests.
- The data folder is `0700` and the database file is `0600`.
- The renderer can't navigate away or open windows. External links open in the default browser.
- Every state change is written to `activity_logs`.

Phase 6 added permission levels and approval requests (see above). Later phases add encryption at rest for sensitive memories (macOS Keychain-held key), and local authentication.

## Database schema

Migration `0002_message_search.sql` adds the `messages_fts` full-text index, kept in sync by triggers. Migration `0001_initial.sql` creates every table from the spec: `users`, `app_settings`, `activity_logs`, `conversations`, `messages`, `memories`, `knowledge_documents`, `document_chunks`, `embeddings`, `projects`, `tasks`, `reminders`, `agent_executions`, `approval_requests`, plus `schema_migrations`.

Key safeguards:
- `memories.status` defaults to `unconfirmed`, so uncertain information is never stored as a confirmed fact.
- Every memory carries `source`, `confidence` and timestamps.
- `knowledge_documents.sha256` is unique, which enables duplicate detection.

## Adding a feature module

1. Add a new migration file `NNNN_name.sql` if the feature needs schema changes. Never edit an existing migration.
2. Put the logic in a new backend package (e.g. `personal_ai/memory/`) and the routes in `api/routes/`.
3. Add the page to `frontend/src/pages`, register it in `App.tsx`, and set its `phase` in `navigation.ts`.
4. Add tests for the backend and the UI.
