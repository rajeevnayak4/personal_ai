# My Personal AI

A private, local-first AI assistant for macOS. Everything runs and stays on this computer.

**Status: Phase 6 (agents and automation) complete.** Phase 6 adds the Agent Centre and the Developer Centre. In the Agent Centre you describe a multi-step task ("organise my university documents", "make a spreadsheet from these files") and the local model plans it. Routine steps inside your approved folders run on their own. Sensitive steps wait for your OK. Each result is checked, and the report says exactly what worked and what didn't. The agent can also work in apps such as Notes, Calendar, Mail drafts, Safari and Finder, and, once you allow Accessibility, read and click in app windows. In the Developer Centre, a local coding model reads your projects, explains, debugs and proposes changes as a diff you approve. Code runs in a macOS sandbox. Phase 5 added Tasks and Projects. You can type tasks in plain English ("remind me tomorrow at 9 AM to call the dentist"), and each one is shown to you as it was understood before it's saved. Tasks can repeat, and reminders arrive as macOS notifications. There are day, week and month plans, and projects and goals show progress. Phase 4 added a Knowledge Base, where you can import documents and get chat answers that cite the page. It also adds Documents, which writes resumes, letters, reports and emails using only your own information. Phase 3 added a persistent memory. The assistant learns from your conversations, and it treats nothing it learns as fact until you confirm it. Phase 2 added private AI chat through Ollama, with streaming replies, multiple conversations, search, Markdown, attachments and a model manager. Phase 1 built the desktop app, backend, database, navigation, dashboard and settings.

## Requirements

- macOS (built and tested on an Intel Mac running macOS 15)
- [uv](https://docs.astral.sh/uv/), which installs Python 3.12 for you
- Node.js 20 or later

Homebrew is not needed.

## First-time setup

```bash
cd ~/Desktop/Personal_AI
scripts/setup.sh            # Python + npm dependencies
scripts/install-ollama.sh   # local AI engine (official build, checksum-verified, no admin rights)
```

Then open **Settings → AI models** in the app and download a model. `llama3.2:3b` is the recommended default for this Mac.

The app starts Ollama when it launches, with Ollama's cloud features turned off, and stops it when you quit. If Ollama was already running before the app started, the app uses it and leaves it running.

## Run

```bash
cd desktop && npm start   # build and launch the app
scripts/dev.sh            # development mode with hot reload
```

On first launch the app asks what to call you, then opens the dashboard.

## Test

```bash
scripts/test.sh
```

This runs:
- backend tests (pytest), including live tests against Ollama when it's running
- the frontend typecheck and tests (vitest)
- a full Electron smoke test against a throwaway data folder. When Ollama is installed, the smoke test also holds a real conversation through the UI. It then checks that a made-up fact from that conversation is learned as unconfirmed, confirms it, and asks about it in a new conversation.

## Using chat

- **Enter** sends. **Shift+Enter** adds a new line. **⌘N** starts a new chat.
- **Stop** ends a reply early and keeps what was written so far.
- Hover over a reply to copy it or regenerate it.
- The icons in the conversation header rename, summarise, export (Markdown or JSON) and delete.
- You can attach images (vision models only, e.g. `gemma3:4b`), PDF, Word (.docx), Excel (.xlsx), text and code files. An attachment is read for that conversation only. To keep a document for later questions, import it into the Knowledge Base.
- On this Intel Mac, expect about 8–10 words per second from `llama3.2:3b`. The first reply after starting takes a few extra seconds while the model loads.

## Using memory

Open **Memory Centre** in the sidebar.

- **How learning works.** After each reply, once chat has been idle for a moment, the assistant reads what *you* wrote and proposes things worth remembering.
- **What it keeps out.** It drops anything it cannot find in your own words. It never stores passwords, PINs, card numbers or keys.
- **Review.** Proposals wait under **Review**, and the sidebar badge shows how many. Unconfirmed memories may be used in answers, but they are labelled as uncertain. Sensitive ones (health, money and similar) are not used until you confirm them.
- **Managing memories.** **Confirm**, **Edit** (edited memories count as confirmed), **✕** to reject, **History icon** to mark one outdated, and **Delete** to remove one permanently. Outdated memories are kept under **History** but are never used.
- **Changes.** When something changes ("I now work at…"), the new memory is shown as *would replace* the old one. The old one is retired only when you confirm.
- **Search** matches by meaning, using `nomic-embed-text`, and also by words.
- **Details.** Expand a memory with **›** to see its earlier versions, related memories and how often it was used.
- **In chat.** Each reply shows **Used N memories**. The 🧠 icon in a conversation's header re-scans that conversation.
- **Export and import.** **Memory settings** exports and imports a JSON file and can turn learning or memory use off.
- **Adding your own.** **Add memory** stores a fact you enter yourself, confirmed straight away.
- **Speed.** Learning runs on the CPU and takes about 10–30 seconds per message. It never slows down a reply that is being written.
- **Limits.** The 3B model sometimes picks the wrong topic. If it is unsure, it leans towards marking things sensitive. Fix either with **Edit**.

## Using the Knowledge Base

Open **Knowledge Base** in the sidebar.

- **Import.** Drop in, or choose, PDF, Word (.docx), Excel (.xlsx), CSV, text, Markdown or code files, up to 50 MB each. They are copied into your private data folder.
- **Reading and indexing.** Each file is read in the background, page by page. It is split into passages and indexed both by meaning (`nomic-embed-text`) and by keywords. The assistant also suggests a category and writes a one-line summary, and you can change the category at any time.
  - On this Mac, a 100-page PDF takes about a minute to index.
  - Indexing pauses while the assistant is answering.
- **Duplicates.** An identical file is refused, with a link to the copy you already have. A near-copy (for example, another version of the same document) is imported but flagged.
- **What can't be read.** Scanned PDFs (images only) and password-protected PDFs are reported with the reason. Text recognition (OCR) isn't supported yet. Old `.doc` and `.xls` files need to be saved as `.docx` or `.xlsx` first.
- **Search.** The search box finds passages by meaning or by words. Click a result to open the document at that passage.
- **In chat.** When the setting is on, every chat checks your library first. Answers cite passages as [1], [2], and the sources under the reply link to the exact page.
- **Focused chats.** **Ask about this document** starts a chat that reads only that document. Remove the focus with the × on the chip in the chat header.
- **Deleting.** Deleting a document removes the stored copy and its index.

## Writing documents

Open **Documents**, pick Resume, Cover letter, Report, Email or Other, add instructions (for example, paste a job advert) and optionally choose documents from your library.

- **What it's written from.** The text uses only your **confirmed** memories, the chosen documents and your instructions. Sensitive memories are left out unless you tick the box. Missing details become `[placeholders]`.
- **Checks.** After writing, two checks that don't use the AI model list what to verify: names and numbers found in none of your information, and statements your information doesn't support.
  - Small models do still pad text with generic claims ("collaborated with cross-functional teams"). These checks catch them, but always read the result before you send it.
- **Editing and exporting.** Edit the Markdown, then export to **Word**, **PDF** (made locally by the app) or **Markdown**.
- **Speed.** A cover letter takes about a minute on this Mac.

## Tasks and projects

Open **Tasks** and type a task the way you'd say it. Before anything is saved, the box underneath shows what was understood: title, date, time, priority, repeat, project and reminder. Change anything there, then press **Add**.

- **What it understands:**
  - Dates and times: "tomorrow", "next Friday", "on the 20th", "14 March", "in 2 hours", "tonight", "at 4pm".
  - Repeats: "every Monday, Wednesday and Friday", "every 2 weeks", "on the 20th every month", "every weekday".
  - Other details: `!high` / "urgent" for priority, `#garden` for a project (created when you save), "for 30 min" as an estimate.
- **Guesses are shown, never silent.** If you write "dinner at 7" with no am/pm, the time is read as 7 pm and a warning says so. A time that has already passed rolls to tomorrow, with a note. An impossible date or time such as "31 February" or "25:00" is left in the title and flagged. Whether 3/4 means 3 April or March 4 is set in **Settings → Tasks & reminders**.
- **Reminders.**
  - Reminders are checked every few seconds and arrive as macOS notifications. Click one to open Tasks.
  - A reminder also stays at the top of Tasks until you snooze it (10 minutes, 1 hour or tomorrow at 9 am), mark the task done, or dismiss it.
  - If the app wasn't running when a reminder was due, it appears when the app next starts, marked as missed.
  - Notifications can be turned off in Settings. Reminders still appear inside the app.
- **Repeating tasks.** Tick one off and the next occurrence is created, with its reminders at the same offset ("30 minutes before"). Times stay at the same local time across daylight-saving changes.
- **Views.** Today (including overdue), Upcoming, No date and Done, plus **Next up**, which ranks tasks by how overdue they are, how soon they're due and their priority.
- **Plan.** Day, week (Monday to Sunday) and month calendar views of what's due. **Suggest a plan** asks the local model to arrange those tasks, using only tasks from your list. The plan is saved and you can edit it. It never changes your tasks. A week plan takes about 1 to 2 minutes on this Mac.
- **Projects and goals.**
  - Projects have a priority, a target date and a status, and a progress bar based on their tasks (cancelled tasks don't count).
  - Deleting a project asks whether to keep its tasks.
  - A goal is measured either by its linked tasks, or by a number you log (km run, money saved), with a history of each entry.
  - When a goal reaches its target you're told, but you decide when to mark it achieved.
- **In chat.**
  - Write "remind me…" or "add a task…" and the reply comes with a card showing the task and a **Create** button. Nothing is saved unless you press it.
  - Questions about your schedule ("what do I have on this week?") let the assistant see your next 7 days of tasks.

## Agent Centre

Open **Agent Centre**, describe what you want done, and press **Start task**. The local model (qwen2.5-coder:7b; change it in **Settings → Agent permissions**) makes a plan from 37 tools: files, documents and spreadsheets, sandboxed Python, JavaScript and terminal commands, your tasks, memories and documents, and apps on your Mac.

- **Every step is classified before it runs:**
  - **Routine** steps run automatically: reading, searching, and creating files inside your approved folders, running code in the sandbox, read-only commands.
  - **Asks first:** replacing an existing file, moving something to the Trash, anything outside your approved folders, the first time an app is controlled.
  - **Sensitive:** sending email or messages, visiting websites, network commands, anything with words like Send, Delete, Buy or Install. These always ask, even in trusted apps.
  - **Blocked** steps never run: `~/.ssh` and other key and password folders, the app's own data and code, system folders, terminals, password managers, `sudo`, shell scripts and other ways around these rules.
- **Approval cards** show the exact action, its arguments and the reason it needs your OK. The choices are **Allow once**, **Always allow <App>** (for app control only) and **Deny**. Approvals also arrive as macOS notifications, and the sidebar shows how many are waiting.
- **Approved folders.** Only `~/Personal AI Workspace` is approved at first, for reading and writing. Add others with **Add folder…**, as read-only or read and write. Folders containing the app's data or code can only be added read-only.
- **Honest reports.** Each result is checked: the file exists with the right contents, the spreadsheet opens, the code exited with 0. A failed check is a failed step. The report is built from the step records, not written by the model. It lists completed, failed, declined and skipped steps, and every changed file with **Show in Finder**. Replaced files are backed up in `Personal AI Workspace/.history/`. Moved-to-Trash files can be put back from the Trash.
- **Memory.** A one-line record of each finished task is offered to Memory as unconfirmed.
- **Apps and screen.** Scripted actions (notes, calendar events, mail drafts, Safari, Music) work after macOS asks you once per app. To let the agent read windows, click, type and use menus, open **System Settings → Privacy & Security → Accessibility** and turn it on for My Personal AI. When developing, turn it on for the terminal or editor you start the app from. The Agent Centre has a button that opens that page.
- **Permission levels** (Settings → Agent permissions) can make each kind of action (read, write, run, control apps, send) automatic, ask every time, or off. They can only make the agent stricter.

## Developer Centre

Choose a folder (add project folders in the Agent Centre first) and, if it contains several, a project.

- **Overview:** languages, frameworks, dependencies, entry points, tests and Git status, read directly from the files.
- **Files:** browse and read. Secret files (`.env`, keys) are hidden and refused.
- **Assistant:** ask, explain, debug, refactor, generate, review, SQL and Git help. The most relevant files (or the file you opened) are sent to the local coding model with line numbers, and the answer names the files it read.
- **Edit with AI:** the model writes a new version of one file, and you see the exact diff. **Apply** writes it only if the folder is read and write and the file hasn't changed since. The old version is kept in `.history/developer/`.
- **Run code:** Python or JavaScript in the macOS sandbox. It has no network, can read the project, can't change your files, and is stopped after 20 seconds.

## Where your data lives

Agent output goes to `~/Personal AI Workspace/` (and any folders you approve). `~/Library/Application Support/PersonalAI/` contains the database (including conversations, memories and written documents), imported documents (`documents/`), chat attachments, backups and logs. Only your user account can read it. AI models are stored by Ollama in `~/.ollama/models`. To make a backup, go to **Settings → Data & storage → Back up now**.

## Project layout

```
backend/        FastAPI app (personal_ai/), tests/
desktop/        electron/ (main + preload), frontend/ (React + TS)
scripts/        setup.sh, install-ollama.sh, dev.sh, test.sh
documentation/  COMPATIBILITY_REPORT.md, ARCHITECTURE.md
configuration/  environment variable reference
```

## Roadmap

1. Foundation ✅
2. Local AI (Ollama) and chat ✅
3. Persistent memory ✅
4. Knowledge base ✅
5. Productivity ✅
6. Agents and automation ✅
7. Voice, multiple models, research
8. Security hardening and installer
