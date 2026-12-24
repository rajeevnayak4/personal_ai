// Electron main process for My Personal AI.
//
// Responsibilities:
//   1. Start the Python backend on a free loopback port with a random
//      per-launch API token, and stop it on quit.
//   2. Create a locked-down browser window (no Node in the renderer,
//      context isolation, sandbox, no navigation away from the app).
//   3. Hand the API address and token to the renderer over IPC.

const { app, BrowserWindow, ipcMain, dialog, shell, Menu, Notification } = require("electron");
const { spawn } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");

const DEV_URL = process.env.VITE_DEV_SERVER_URL || null;
const SMOKE_TEST = process.env.PAI_SMOKE_TEST === "1";
const ROOT = path.resolve(__dirname, "..", "..");
const BACKEND_DIR = path.join(ROOT, "backend");
const BACKEND_PYTHON = path.join(BACKEND_DIR, ".venv", "bin", "python");

let backend = null;
let backendLog = [];
let mainWindow = null;
const runtime = { apiBase: null, token: crypto.randomBytes(32).toString("hex") };

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

async function waitForHealth(url, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (backend && backend.exitCode !== null) {
      throw new Error(`Backend exited with code ${backend.exitCode}`);
    }
    try {
      const res = await fetch(`${url}/api/health`);
      if (res.ok) return;
    } catch {
      /* not up yet */
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error("Backend did not become ready in time");
}

async function startBackend() {
  if (!fs.existsSync(BACKEND_PYTHON)) {
    throw new Error(
      `Backend environment not found at ${BACKEND_PYTHON}.\nRun scripts/setup.sh first.`
    );
  }
  const port = await freePort();
  runtime.apiBase = `http://127.0.0.1:${port}`;
  backend = spawn(BACKEND_PYTHON, ["-m", "personal_ai"], {
    cwd: BACKEND_DIR,
    env: {
      ...process.env,
      PAI_HOST: "127.0.0.1",
      PAI_PORT: String(port),
      PAI_TOKEN: runtime.token,
      PYTHONUNBUFFERED: "1",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  const capture = (chunk) => {
    const text = chunk.toString();
    process.stdout.write(`[backend] ${text}`);
    backendLog.push(text);
    if (backendLog.length > 200) backendLog = backendLog.slice(-200);
  };
  backend.stdout.on("data", capture);
  backend.stderr.on("data", capture);
  backend.on("exit", (code) => console.log(`[backend] exited with code ${code}`));
  await waitForHealth(runtime.apiBase, 30_000);
}

function stopBackend() {
  if (backend && backend.exitCode === null) {
    backend.kill("SIGTERM");
    const proc = backend;
    setTimeout(() => proc.exitCode === null && proc.kill("SIGKILL"), 3000).unref();
  }
}

function isAppUrl(url) {
  if (DEV_URL) return url.startsWith(DEV_URL);
  return url.startsWith("file://");
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 900,
    minHeight: 600,
    title: "My Personal AI",
    titleBarStyle: "hiddenInset",
    backgroundColor: "#0f1115",
    show: !SMOKE_TEST,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      spellcheck: true,
    },
  });

  // Never let the renderer open new windows or navigate away from the app.
  // External http(s) links open in the user's default browser instead.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  mainWindow.webContents.on("will-navigate", (event, url) => {
    if (!isAppUrl(url)) event.preventDefault();
  });

  if (DEV_URL) {
    mainWindow.loadURL(DEV_URL);
  } else {
    mainWindow.loadFile(path.join(__dirname, "..", "dist", "index.html"));
  }

  if (SMOKE_TEST) runSmokeTest();
}

// Headless check used by `npm run smoke`: waits for the dashboard to render,
// captures a screenshot of each main page and exits with a status code.
async function runSmokeTest() {
  const out = process.env.PAI_SMOKE_OUT || path.join(ROOT, "scripts", "smoke-output");
  fs.mkdirSync(out, { recursive: true });
  const wc = mainWindow.webContents;
  const waitFor = async (js, ms = 15000) => {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      if (await wc.executeJavaScript(js).catch(() => false)) return true;
      await new Promise((r) => setTimeout(r, 200));
    }
    return false;
  };
  try {
    await new Promise((r) => wc.once("did-finish-load", r));
    const ready = await waitFor(`!!document.querySelector('[data-page]')`);
    if (!ready) throw new Error("App did not render a page");
    // First run: complete onboarding through the real form.
    const first = await wc.executeJavaScript(`document.querySelector('[data-page]').dataset.page`);
    if (first === "onboarding") {
      fs.writeFileSync(path.join(out, "onboarding.png"), (await wc.capturePage()).toPNG());
      await wc.executeJavaScript(`(() => {
        const input = document.querySelector('#display-name');
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
        setter.call(input, ${JSON.stringify(process.env.PAI_SMOKE_NAME || "Smoke Test")});
        input.dispatchEvent(new Event('input', { bubbles: true }));
        setTimeout(() => document.querySelector('form button[type=submit]').click(), 50);
      })()`);
      if (!(await waitFor(`document.querySelector('[data-page]')?.dataset.page === 'dashboard'`))) {
        throw new Error("Onboarding did not lead to the dashboard");
      }
    }
    const pages = (process.env.PAI_SMOKE_PAGES || "dashboard,settings,chat").split(",");
    const report = [];
    for (const page of pages) {
      await wc.executeJavaScript(`location.hash = '#/${page === "dashboard" ? "" : page}'`);
      await new Promise((r) => setTimeout(r, 900));
      const info = await wc.executeJavaScript(
        `({ page: document.querySelector('[data-page]')?.dataset.page,
            error: document.querySelector('[data-error]')?.textContent || null,
            title: document.querySelector('h1')?.textContent })`
      );
      const img = await wc.capturePage();
      fs.writeFileSync(path.join(out, `${page.replace(/\//g, "-")}.png`), img.toPNG());
      report.push(info);
    }
    // Optional real conversation through the UI (needs Ollama + a chat model).
    if (process.env.PAI_SMOKE_CHAT) {
      await wc.executeJavaScript(`location.hash = '#/chat'`);
      const ready = await waitFor(`(() => { const t = document.querySelector('textarea[aria-label=Message]');
        return !!t && !t.disabled; })()`, 30000);
      if (!ready) throw new Error("Chat composer never became ready (is Ollama running with a model?)");
      await wc.executeJavaScript(`(() => {
        const t = document.querySelector('textarea[aria-label=Message]');
        const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
        setter.call(t, ${JSON.stringify(process.env.PAI_SMOKE_CHAT)});
        t.dispatchEvent(new Event('input', { bubbles: true }));
        setTimeout(() => t.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })), 50);
      })()`);
      const started = Date.now();
      const streamed = await waitFor(`!!document.querySelector('[data-streaming] .markdown')`, 60000);
      if (streamed) fs.writeFileSync(path.join(out, "chat-streaming.png"), (await wc.capturePage()).toPNG());
      const finished = await waitFor(`!document.querySelector('[data-streaming]') &&
        !!document.querySelector('.msg-assistant .msg-meta')?.textContent.includes('tok/s')`, 180000);
      if (!finished) throw new Error("No completed assistant reply");
      await waitFor(`document.querySelector('.thread-title')?.textContent !== 'New conversation'`, 30000);
      const chat = await wc.executeJavaScript(`({
        page: 'chat-conversation',
        error: document.querySelector('[data-error]')?.textContent || null,
        title: document.querySelector('.thread-title')?.textContent,
        reply: document.querySelector('.msg-assistant .markdown')?.innerText.slice(0, 300),
        meta: document.querySelector('.msg-assistant .msg-meta')?.textContent,
      })`);
      chat.seconds = Math.round((Date.now() - started) / 1000);
      await new Promise((r) => setTimeout(r, 500));
      fs.writeFileSync(path.join(out, "chat.png"), (await wc.capturePage()).toPNG());
      report.push(chat);

      // Memory: the chat above should be learned in the background (unconfirmed), then recalled once confirmed.
      if (process.env.PAI_SMOKE_RECALL) {
        await wc.executeJavaScript(`location.hash = '#/memory'`);
        const learnedAt = Date.now();
        const learned = await waitFor(`(() => {
          const tab = [...document.querySelectorAll('.tabs button')].find((b) => b.textContent.startsWith('Review'));
          if (tab && tab.getAttribute('aria-selected') !== 'true') tab.click();
          return !!document.querySelector('.memory-item.status-unconfirmed');
        })()`, 180000);
        if (!learned) throw new Error("No memory was learned from the conversation");
        await new Promise((r) => setTimeout(r, 500));
        fs.writeFileSync(path.join(out, "memory-review.png"), (await wc.capturePage()).toPNG());
        const memory = await wc.executeJavaScript(`({
          page: 'memory-review',
          error: document.querySelector('[data-error]')?.textContent || null,
          learned: [...document.querySelectorAll('.memory-item .memory-text p:first-child')].map((p) => p.textContent.trim()),
        })`);
        memory.seconds = Math.round((Date.now() - learnedAt) / 1000);
        await wc.executeJavaScript(`document.querySelectorAll('.memory-item.status-unconfirmed .btn-primary')
          .forEach((b) => b.click())`);
        await waitFor(`!document.querySelector('.memory-item.status-unconfirmed')`, 15000);
        report.push(memory);

        // New conversation that depends on the confirmed memory.
        await wc.executeJavaScript(`location.hash = '#/chat'`);
        await new Promise((r) => setTimeout(r, 600));
        await wc.executeJavaScript(`[...document.querySelectorAll('button')].find((b) => /new chat/i.test(b.textContent))?.click()`);
        await waitFor(`(() => { const t = document.querySelector('textarea[aria-label=Message]');
          return !!t && !t.disabled && !document.querySelector('.msg-assistant'); })()`, 30000);
        await wc.executeJavaScript(`(() => {
          const t = document.querySelector('textarea[aria-label=Message]');
          const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
          setter.call(t, ${JSON.stringify(process.env.PAI_SMOKE_RECALL)});
          t.dispatchEvent(new Event('input', { bubbles: true }));
          setTimeout(() => t.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })), 50);
        })()`);
        const recalled = await waitFor(`!document.querySelector('[data-streaming]') &&
          !!document.querySelector('.msg-assistant .msg-meta')?.textContent.includes('tok/s')`, 180000);
        if (!recalled) throw new Error("No reply to the recall question");
        await wc.executeJavaScript(`document.querySelector('.memories-used')?.setAttribute('open', '')`);
        await new Promise((r) => setTimeout(r, 500));
        fs.writeFileSync(path.join(out, "chat-recall.png"), (await wc.capturePage()).toPNG());
        report.push(await wc.executeJavaScript(`({
          page: 'chat-recall',
          error: document.querySelector('[data-error]')?.textContent || null,
          reply: document.querySelector('.msg-assistant .markdown')?.innerText.slice(0, 300),
          memoriesUsed: document.querySelector('.memories-used summary')?.textContent || null,
        })`));
      }
    }
    // Knowledge Base and Documents: import a real PDF through the file picker, ask about it, write and export.
    if (process.env.PAI_SMOKE_KB_FILE) {
      const file = process.env.PAI_SMOKE_KB_FILE;
      const b64 = fs.readFileSync(file).toString("base64");
      await wc.executeJavaScript(`location.hash = '#/knowledge'`);
      if (!(await waitFor(`!!document.querySelector('input[aria-label="Import files"]')`, 15000))) {
        throw new Error("Knowledge Base did not render");
      }
      await wc.executeJavaScript(`(() => {
        const bytes = Uint8Array.from(atob(${JSON.stringify(b64)}), (c) => c.charCodeAt(0));
        const dt = new DataTransfer();
        dt.items.add(new File([bytes], ${JSON.stringify(path.basename(file))}, { type: "application/pdf" }));
        const input = document.querySelector('input[aria-label="Import files"]');
        input.files = dt.files;
        input.dispatchEvent(new Event('change', { bubbles: true }));
      })()`);
      const kbAt = Date.now();
      const indexed = await waitFor(`(() => {
        const li = document.querySelector('.doc-list li');
        return !!li && li.dataset.docStatus === 'indexed' && li.textContent.includes('Ready') &&
          !!li.querySelector('.doc-summary');
      })()`, 240000);
      if (!indexed) throw new Error("The imported document was not indexed and categorised");
      const kb = await wc.executeJavaScript(`({
        page: 'knowledge',
        error: document.querySelector('[data-error]')?.textContent || null,
        document: document.querySelector('.doc-list .doc-title')?.textContent,
        category: document.querySelector('.doc-list .badge')?.textContent,
        summary: document.querySelector('.doc-list .doc-summary')?.textContent,
      })`);
      kb.seconds = Math.round((Date.now() - kbAt) / 1000);
      fs.writeFileSync(path.join(out, "knowledge.png"), (await wc.capturePage()).toPNG());
      report.push(kb);

      await wc.executeJavaScript(`document.querySelector('.doc-list a').click()`);
      await waitFor(`!!document.querySelector('.chunks li')`, 15000);
      await new Promise((r) => setTimeout(r, 400));
      fs.writeFileSync(path.join(out, "knowledge-document.png"), (await wc.capturePage()).toPNG());
      await wc.executeJavaScript(`[...document.querySelectorAll('button')].find((b) => /ask about this document/i.test(b.textContent)).click()`);
      await waitFor(`!!document.querySelector('.focus-chips') && (() => { const t = document.querySelector('textarea[aria-label=Message]');
        return !!t && !t.disabled; })()`, 30000);
      await wc.executeJavaScript(`(() => {
        const t = document.querySelector('textarea[aria-label=Message]');
        const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
        setter.call(t, ${JSON.stringify(process.env.PAI_SMOKE_KB_QUESTION || "What does this document say?")});
        t.dispatchEvent(new Event('input', { bubbles: true }));
        setTimeout(() => t.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })), 50);
      })()`);
      const answered = await waitFor(`!document.querySelector('[data-streaming]') &&
        !!document.querySelector('.msg-assistant .msg-meta')?.textContent.includes('tok/s')`, 180000);
      if (!answered) throw new Error("No answer about the document");
      await new Promise((r) => setTimeout(r, 500));
      fs.writeFileSync(path.join(out, "chat-document.png"), (await wc.capturePage()).toPNG());
      report.push(await wc.executeJavaScript(`({
        page: 'chat-document',
        error: document.querySelector('[data-error]')?.textContent || null,
        focus: document.querySelector('.focus-chips')?.textContent,
        reply: document.querySelector('.msg-assistant .markdown')?.innerText.slice(0, 400),
        sources: [...document.querySelectorAll('.sources li')].map((l) => l.textContent),
      })`));

      // Documents: a few made-up confirmed facts, then a cover letter written from them, exported as PDF.
      if (process.env.PAI_SMOKE_WRITE) {
        await wc.executeJavaScript(`(async () => {
          const { apiBase, token } = window.personalAI;
          for (const [content, topic] of ${process.env.PAI_SMOKE_FACTS || "[]"}) {
            await fetch(apiBase + '/api/memories', { method: 'POST', headers: { Authorization: 'Bearer ' + token,
              'Content-Type': 'application/json' }, body: JSON.stringify({ content, category: 'personal', topic }) });
          }
        })()`);
        await wc.executeJavaScript(`location.hash = '#/documents'`);
        await waitFor(`!!document.querySelector('textarea[aria-label=Instructions]')`, 15000);
        await wc.executeJavaScript(`(() => {
          [...document.querySelectorAll('.kind-picker button')].find((b) => b.textContent === 'Cover letter').click();
          const t = document.querySelector('textarea[aria-label=Instructions]');
          const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
          setter.call(t, ${JSON.stringify(process.env.PAI_SMOKE_WRITE)});
          t.dispatchEvent(new Event('input', { bubbles: true }));
        })()`);
        await new Promise((r) => setTimeout(r, 300));
        await wc.executeJavaScript(`document.querySelector('.writer-form button[type=submit]').click()`);
        const writeAt = Date.now();
        await waitFor(`!!document.querySelector('[data-streaming] .markdown')`, 120000);
        fs.writeFileSync(path.join(out, "documents-writing.png"), (await wc.capturePage()).toPNG());
        const written = await waitFor(`!!document.querySelector('[data-written-doc] .doc-preview') &&
          !!(document.querySelector('.doc-checks') || document.querySelector('.check-ok'))`, 300000);
        if (!written) throw new Error("No document was written");
        await new Promise((r) => setTimeout(r, 500));
        fs.writeFileSync(path.join(out, "documents.png"), (await wc.capturePage()).toPNG());
        const doc = await wc.executeJavaScript(`({
          page: 'documents',
          error: document.querySelector('[data-error]')?.textContent || null,
          title: document.querySelector('.writer-header h2')?.textContent,
          text: document.querySelector('.doc-preview')?.innerText.slice(0, 1500),
          placeholders: [...document.querySelectorAll('.doc-checks .chip:not(.warn)')].map((c) => c.textContent),
          unverified: [...document.querySelectorAll('.doc-checks .chip.warn')].map((c) => c.textContent),
          unsupported: [...document.querySelectorAll('.unsupported li')].map((c) => c.textContent),
        })`);
        doc.seconds = Math.round((Date.now() - writeAt) / 1000);
        await wc.executeJavaScript(`[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'PDF').click()`);
        doc.pdf = (await waitFor(`!!document.querySelector('.text-ok')?.textContent.startsWith('Saved')`, 30000))
          ? await wc.executeJavaScript(`document.querySelector('.text-ok').textContent`) : null;
        if (!doc.pdf) doc.error = "PDF export failed";
        report.push(doc);
      }
    }
    // Tasks: typed quick add with preview, a reminder that fires a notification,
    // a repeating task in a project, the planner and the projects page.
    if (process.env.PAI_SMOKE_TASKS) {
      const typeTask = async (text) => {
        await wc.executeJavaScript(`(() => {
          const input = document.querySelector('[data-quick-add] input[aria-label="New task"]');
          const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
          setter.call(input, ${JSON.stringify(text)});
          input.dispatchEvent(new Event('input', { bubbles: true }));
        })()`);
        if (!(await waitFor(`!!document.querySelector('[data-task-preview] [data-preview-title]')?.value`, 10000))) {
          throw new Error(`No preview for “${text}”`);
        }
        await new Promise((r) => setTimeout(r, 400));
        return wc.executeJavaScript(`({
          title: document.querySelector('[data-preview-title]').value,
          date: document.querySelector('[data-preview-date]').value,
          time: document.querySelector('[data-preview-time]').value,
          remind: document.querySelector('[data-preview-remind]').checked,
          chips: [...document.querySelectorAll('[data-task-preview] .chip')].map((c) => c.textContent),
          warnings: [...document.querySelectorAll('[data-preview-warnings] li')].map((c) => c.textContent),
        })`);
      };
      const save = async (title) => {
        await wc.executeJavaScript(`document.querySelector('[data-quick-save]').click()`);
        const saved = await waitFor(`document.querySelector('[data-quick-add] input[aria-label="New task"]').value === ''
          && !document.querySelector('[data-quick-add] [data-error]')`, 10000);
        if (!saved) throw new Error(`Task “${title}” was not saved`);
      };
      await wc.executeJavaScript(`location.hash = '#/tasks'`);
      await waitFor(`!!document.querySelector('[data-quick-add]')`);
      const tasks = { page: "tasks", error: null };
      tasks.reminder = await typeTask("remind me in 1 minute to stretch !high");
      fs.writeFileSync(path.join(out, "tasks-preview.png"), (await wc.capturePage()).toPNG());
      await save(tasks.reminder.title);
      tasks.repeating = await typeTask("water the plants every monday at 6pm #garden");
      await save(tasks.repeating.title);
      tasks.dinner = await typeTask("dinner with Sam at 7");
      await save(tasks.dinner.title);
      const firedAt = Date.now();
      while (!smokeNotifications.length && Date.now() - firedAt < 100000) await new Promise((r) => setTimeout(r, 500));
      tasks.notifications = [...smokeNotifications];
      tasks.notifySeconds = Math.round((Date.now() - firedAt) / 1000);
      if (!smokeNotifications.length) tasks.error = "Reminder notification did not arrive";
      await waitFor(`!!document.querySelector('[data-attention]')`, 35000);
      await new Promise((r) => setTimeout(r, 500));
      fs.writeFileSync(path.join(out, "tasks.png"), (await wc.capturePage()).toPNG());
      tasks.attention = await wc.executeJavaScript(`[...document.querySelectorAll('[data-attention] strong')].map((s) => s.textContent)`);
      // Complete the repeating task from the Upcoming view: its next occurrence is created.
      await wc.executeJavaScript(`location.hash = '#/tasks?tab=upcoming'`);
      await waitFor(`!!document.querySelector('[data-task-title="Water the plants"] [data-complete]')`);
      await wc.executeJavaScript(`document.querySelector('[data-task-title="Water the plants"] [data-complete]').click()`);
      tasks.next = (await waitFor(`!!document.querySelector('[data-next-occurrence]')`, 10000))
        ? await wc.executeJavaScript(`document.querySelector('[data-next-occurrence]').textContent`) : null;
      if (!tasks.next) tasks.error = tasks.error || "Completing a repeating task did not schedule the next one";
      // Planner: week and month.
      await wc.executeJavaScript(`location.hash = '#/tasks?tab=plan'`);
      await waitFor(`!!document.querySelector('[data-planner] [data-plan-stats]')`);
      await wc.executeJavaScript(`document.querySelector('[data-period=week]').click()`);
      await new Promise((r) => setTimeout(r, 800));
      fs.writeFileSync(path.join(out, "tasks-week.png"), (await wc.capturePage()).toPNG());
      await wc.executeJavaScript(`document.querySelector('[data-period=month]').click()`);
      await waitFor(`!!document.querySelector('[data-month-grid]')`);
      await new Promise((r) => setTimeout(r, 500));
      fs.writeFileSync(path.join(out, "tasks-month.png"), (await wc.capturePage()).toPNG());
      tasks.week = await wc.executeJavaScript(`document.querySelector('[data-plan-stats]').textContent`);
      if (process.env.PAI_SMOKE_PLAN) {
        await wc.executeJavaScript(`document.querySelector('[data-period=week]').click()`);
        await waitFor(`document.querySelector('.plan-card h2')?.textContent.includes('week') && !!document.querySelector('[data-write-plan]:not(:disabled)')`);
        await wc.executeJavaScript(`document.querySelector('[data-write-plan]').click()`);
        const planAt = Date.now();
        const planned = await waitFor(`!!document.querySelector('[data-plan-text]') && !!document.querySelector('[data-write-plan]')`, 240000);
        tasks.plan = planned ? await wc.executeJavaScript(`document.querySelector('[data-plan-text]').innerText.slice(0, 1200)`) : null;
        tasks.planSeconds = Math.round((Date.now() - planAt) / 1000);
        fs.writeFileSync(path.join(out, "tasks-plan.png"), (await wc.capturePage()).toPNG());
        if (!planned) tasks.error = tasks.error || "No plan was written";
      }
      // Projects: the #garden tag created a project.
      await wc.executeJavaScript(`location.hash = '#/projects'`);
      await waitFor(`!!document.querySelector('[data-project-id]')`);
      tasks.projects = await wc.executeJavaScript(`[...document.querySelectorAll('[data-project-id] strong')].map((s) => s.textContent)`);
      await wc.executeJavaScript(`document.querySelector('[data-project-id] a').click()`);
      await waitFor(`!!document.querySelector('[data-project-progress]')`);
      await new Promise((r) => setTimeout(r, 500));
      tasks.projectProgress = await wc.executeJavaScript(`document.querySelector('[data-project-progress]').textContent`);
      fs.writeFileSync(path.join(out, "project.png"), (await wc.capturePage()).toPNG());
      // Chat offers a task (with a Create button) instead of claiming to have made one.
      if (process.env.PAI_SMOKE_TASK_CHAT) {
        await wc.executeJavaScript(`location.hash = '#/chat'`);
        await waitFor(`!!document.querySelector('button.new-chat')`);
        await wc.executeJavaScript(`document.querySelector('button.new-chat').click()`);
        await waitFor(`(() => { const t = document.querySelector('textarea[aria-label=Message]'); return t && !t.disabled; })()`, 15000);
        await wc.executeJavaScript(`(() => {
          const t = document.querySelector('textarea[aria-label=Message]');
          const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
          setter.call(t, ${JSON.stringify(process.env.PAI_SMOKE_TASK_CHAT)});
          t.dispatchEvent(new Event('input', { bubbles: true }));
          setTimeout(() => document.querySelector('.send-btn').click(), 50);
        })()`);
        const offered = await waitFor(`!!document.querySelector('[data-task-suggestion=offered]')`, 180000);
        tasks.chatReply = await wc.executeJavaScript(`[...document.querySelectorAll('[data-role=assistant] .markdown')].pop()?.innerText.slice(0, 600)`);
        if (!offered) tasks.error = tasks.error || "Chat did not offer the task";
        else {
          fs.writeFileSync(path.join(out, "chat-task.png"), (await wc.capturePage()).toPNG());
          await wc.executeJavaScript(`document.querySelector('[data-create-task]').click()`);
          tasks.chatCreated = await waitFor(`!!document.querySelector('[data-task-suggestion=created]')`, 10000);
        }
      }
      report.push(tasks);
    }

    // Agent Centre: folder picker refusal, a real task with an approval (denied), the report.
    if (process.env.PAI_SMOKE_AGENT_PAGES) {
      const agent = { page: "agents", error: null };
      await wc.executeJavaScript(`location.hash = '#/agents'`);
      await waitFor(`!!document.querySelector('[data-roots] [data-root]')`);
      agent.roots = await wc.executeJavaScript(`[...document.querySelectorAll('[data-root]')].map((r) => r.dataset.root)`);
      if (process.env.PAI_SMOKE_PICK) {
        await wc.executeJavaScript(`document.querySelector('[data-action=pick-folder]').click()`);
        agent.pickRefused = (await waitFor(`!!document.querySelector('.agents-side [data-error]')`, 8000))
          ? await wc.executeJavaScript(`document.querySelector('.agents-side [data-error]').textContent`) : null;
        if (!agent.pickRefused) agent.error = "A folder outside the home folder was not refused";
      }
      fs.writeFileSync(path.join(out, "agents.png"), (await wc.capturePage()).toPNG());
      if (process.env.PAI_SMOKE_AGENT) {
        await waitFor(`!!document.querySelector('[data-action=start-agent]') && !document.querySelector('[data-action=start-agent]').closest('form').querySelector('.muted.small')?.textContent.includes('No model')`);
        await wc.executeJavaScript(`(() => {
          const t = document.querySelector('[data-agent-input]');
          const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
          setter.call(t, ${JSON.stringify(process.env.PAI_SMOKE_AGENT)});
          t.dispatchEvent(new Event('input', { bubbles: true }));
          setTimeout(() => document.querySelector('[data-action=start-agent]').click(), 50);
        })()`);
        const at = Date.now();
        const settled = `(() => { const r = document.querySelector('[data-run]'); return r && ['awaiting_approval', 'succeeded', 'partial', 'failed', 'cancelled'].includes(r.dataset.status); })()`;
        if (!(await waitFor(settled, 420000))) agent.error = "The agent task did not finish or ask for approval";
        agent.firstStop = await wc.executeJavaScript(`document.querySelector('[data-run]')?.dataset.status`);
        fs.writeFileSync(path.join(out, "agent-run.png"), (await wc.capturePage()).toPNG());
        if (agent.firstStop === "awaiting_approval") {
          agent.approval = await wc.executeJavaScript(`document.querySelector('[data-approval]')?.innerText.slice(0, 400)`);
          fs.writeFileSync(path.join(out, "agent-approval.png"), (await wc.capturePage()).toPNG());
          await wc.executeJavaScript(`document.querySelector('[data-approval] [data-action=deny]').click()`);
          await waitFor(`!!document.querySelector('[data-summary]')`, 420000);
        }
        agent.seconds = Math.round((Date.now() - at) / 1000);
        agent.status = await wc.executeJavaScript(`document.querySelector('[data-run]')?.dataset.status`);
        agent.steps = await wc.executeJavaScript(`[...document.querySelectorAll('[data-step]')].map((s) => s.querySelector('.step-tool').textContent + ':' + s.dataset.status)`);
        agent.summary = await wc.executeJavaScript(`document.querySelector('[data-summary]')?.innerText.slice(0, 800)`);
        await new Promise((r) => setTimeout(r, 400));
        fs.writeFileSync(path.join(out, "agent-report.png"), (await wc.capturePage()).toPNG());
        if (!agent.summary) agent.error = agent.error || "No report was shown";
      }
      report.push(agent);
      // Developer Centre: the demo project, its analysis and a sandboxed run.
      const dev = { page: "developer", error: null };
      await wc.executeJavaScript(`location.hash = '#/developer'`);
      await waitFor(`!!document.querySelector('[data-dev-project]')`);
      await wc.executeJavaScript(`(() => {
        const sel = document.querySelector('[data-dev-project]');
        const opt = [...sel.options].find((o) => o.textContent === 'demo-project');
        const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
        setter.call(sel, opt.value);
        sel.dispatchEvent(new Event('change', { bubbles: true }));
      })()`);
      if (!(await waitFor(`!!document.querySelector('[data-analysis]') && document.querySelector('[data-analysis]').textContent.includes('Python')`))) {
        dev.error = "The project analysis did not show";
      }
      dev.analysis = await wc.executeJavaScript(`document.querySelector('[data-analysis]')?.innerText.slice(0, 500)`);
      fs.writeFileSync(path.join(out, "developer.png"), (await wc.capturePage()).toPNG());
      await wc.executeJavaScript(`document.querySelector('[data-tab=files]').click()`);
      await waitFor(`!!document.querySelector('[data-file="calc.py"]')`);
      await wc.executeJavaScript(`document.querySelector('[data-file="calc.py"]').click()`);
      await waitFor(`!!document.querySelector('[data-viewer]')`);
      fs.writeFileSync(path.join(out, "developer-files.png"), (await wc.capturePage()).toPNG());
      await wc.executeJavaScript(`document.querySelector('[data-tab=run]').click()`);
      await waitFor(`!!document.querySelector('[data-run-code]')`);
      await wc.executeJavaScript(`(() => {
        const t = document.querySelector('[data-run-code]');
        const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
        setter.call(t, "import calc\\nprint('2 + 3 =', calc.add(2, 3))\\ntry:\\n    open('/Users/escape.txt', 'w')\\nexcept OSError as e:\\n    print('write outside blocked:', type(e).__name__)\\n");
        t.dispatchEvent(new Event('input', { bubbles: true }));
        setTimeout(() => document.querySelector('[data-action=run-code]').click(), 50);
      })()`);
      if (!(await waitFor(`!!document.querySelector('[data-run-output]')`, 30000))) dev.error = dev.error || "Code did not run";
      dev.run = await wc.executeJavaScript(`document.querySelector('[data-run-output]')?.innerText`);
      if (dev.run && !dev.run.includes("2 + 3 = 5")) dev.error = dev.error || "Sandboxed code gave the wrong output";
      fs.writeFileSync(path.join(out, "developer-run.png"), (await wc.capturePage()).toPNG());
      if (process.env.PAI_SMOKE_DEV_ASK) {
        await wc.executeJavaScript(`document.querySelector('[data-tab=assistant]').click()`);
        await waitFor(`!!document.querySelector('[data-dev-input]')`);
        await wc.executeJavaScript(`(() => {
          const t = document.querySelector('[data-dev-input]');
          const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
          setter.call(t, ${JSON.stringify(process.env.PAI_SMOKE_DEV_ASK)});
          t.dispatchEvent(new Event('input', { bubbles: true }));
          setTimeout(() => document.querySelector('[data-action=dev-ask]').click(), 50);
        })()`);
        const askAt = Date.now();
        const answered = await waitFor(`!!document.querySelector('[data-action=dev-ask]') && !!document.querySelector('[data-role=assistant] .markdown')`, 300000);
        dev.askSeconds = Math.round((Date.now() - askAt) / 1000);
        dev.answer = await wc.executeJavaScript(`[...document.querySelectorAll('[data-role=assistant]')].pop()?.innerText.slice(0, 900)`);
        if (!answered) dev.error = dev.error || "The coding assistant did not answer";
        fs.writeFileSync(path.join(out, "developer-assistant.png"), (await wc.capturePage()).toPNG());
      }
      report.push(dev);
    }
    fs.writeFileSync(path.join(out, "report.json"), JSON.stringify(report, null, 2));
    console.log("[smoke] " + JSON.stringify(report));
    const failed = report.some((r) => r.error);
    app.exit(failed ? 1 : 0);
  } catch (err) {
    console.error("[smoke] FAILED:", err);
    app.exit(1);
  }
}

// Reminders: the backend turns due reminders into notifications; this polls
// for them (over loopback, with the per-launch token) and shows each one as a
// macOS notification. Clicking one opens the Tasks page.
const NOTIFY_EVERY_MS = 10_000;
const smokeNotifications = [];
const shownNotifications = []; // keeps Notification objects alive until clicked
let notifyTimer = null;

async function pollNotifications() {
  if (!runtime.apiBase) return;
  try {
    const headers = { Authorization: `Bearer ${runtime.token}` };
    const res = await fetch(`${runtime.apiBase}/api/notifications/pending`, { headers });
    if (!res.ok) return;
    const { notifications } = await res.json();
    if (!notifications.length) return;
    for (const n of notifications) {
      if (SMOKE_TEST) {
        smokeNotifications.push({ kind: n.kind, title: n.title, body: n.body });
      } else if (Notification.isSupported()) {
        const note = new Notification({ title: n.title, body: n.body, silent: false });
        note.on("click", () => {
          if (!mainWindow) return;
          if (mainWindow.isMinimized()) mainWindow.restore();
          mainWindow.show();
          mainWindow.focus();
          mainWindow.webContents.send("pai:navigate", n.kind === "approval" ? "/agents" : "/tasks");
        });
        note.show();
        shownNotifications.push(note);
        if (shownNotifications.length > 20) shownNotifications.shift();
      }
    }
    await fetch(`${runtime.apiBase}/api/notifications/shown`, {
      method: "POST", headers: { ...headers, "Content-Type": "application/json" },
      body: JSON.stringify({ ids: notifications.map((n) => n.id) }),
    });
  } catch {
    /* backend busy or stopping; try again next time */
  }
}

function startNotifier() {
  if (notifyTimer) return;
  notifyTimer = setInterval(pollNotifications, SMOKE_TEST ? 2000 : NOTIFY_EVERY_MS);
  pollNotifications();
}

// The renderer asks for the backend address + token synchronously at startup.
// Only frames belonging to our app may receive the token.
ipcMain.on("pai:get-runtime", (event) => {
  const url = event.senderFrame?.url || "";
  event.returnValue = isAppUrl(url)
    ? { apiBase: runtime.apiBase, token: runtime.token, platform: process.platform,
        versions: { electron: process.versions.electron, chrome: process.versions.chrome } }
    : null;
});

// Save a written document as PDF. The renderer sends the finished HTML; it is
// printed in a hidden window with scripts off and no network access at all,
// and saved where the user chooses.
const MAX_PDF_HTML = 5 * 1024 * 1024;
// Folder picker for approving folders in the Agent Centre. Only returns the path the user chose.
ipcMain.handle("pai:pick-folder", async (event) => {
  if (!isAppUrl(event.senderFrame?.url || "")) throw new Error("Not allowed");
  if (SMOKE_TEST && process.env.PAI_SMOKE_PICK) return process.env.PAI_SMOKE_PICK;
  const r = await dialog.showOpenDialog(mainWindow, {
    title: "Choose a folder the assistant may use",
    buttonLabel: "Choose folder",
    properties: ["openDirectory", "createDirectory"],
  });
  return r.canceled || !r.filePaths.length ? null : r.filePaths[0];
});

ipcMain.handle("pai:save-pdf", async (event, payload) => {
  if (!isAppUrl(event.senderFrame?.url || "")) throw new Error("Not allowed");
  const html = typeof payload?.html === "string" ? payload.html : "";
  const name = String(payload?.name || "document").replace(/[^\w\- ]/g, "_").slice(0, 100) || "document";
  if (!html || html.length > MAX_PDF_HTML) throw new Error("Nothing to print");
  const win = new BrowserWindow({
    show: false,
    webPreferences: { javascript: false, sandbox: true, contextIsolation: true, nodeIntegration: false,
      partition: "pai-pdf-export", spellcheck: false },
  });
  win.webContents.session.webRequest.onBeforeRequest((details, callback) => {
    callback({ cancel: !details.url.startsWith("data:") });
  });
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (e) => e.preventDefault());
  try {
    await win.loadURL(`data:text/html;charset=utf-8;base64,${Buffer.from(html, "utf8").toString("base64")}`);
    const pdf = await win.webContents.printToPDF({
      pageSize: "A4", printBackground: true, margins: { top: 0.6, bottom: 0.6, left: 0.7, right: 0.7 },
    });
    let target;
    if (SMOKE_TEST && process.env.PAI_SMOKE_OUT) {
      target = path.join(process.env.PAI_SMOKE_OUT, `${name}.pdf`);
    } else {
      const choice = await dialog.showSaveDialog(mainWindow, {
        defaultPath: path.join(app.getPath("documents"), `${name}.pdf`),
        filters: [{ name: "PDF", extensions: ["pdf"] }],
      });
      if (choice.canceled || !choice.filePath) return { saved: null };
      target = choice.filePath;
    }
    fs.writeFileSync(target, pdf);
    return { saved: target };
  } finally {
    win.destroy();
  }
});

app.whenReady().then(async () => {
  if (process.platform === "darwin") {
    Menu.setApplicationMenu(Menu.buildFromTemplate([
      { role: "appMenu" }, { role: "editMenu" }, { role: "viewMenu" }, { role: "windowMenu" },
    ]));
  }
  try {
    await startBackend();
  } catch (err) {
    const tail = backendLog.join("").split("\n").slice(-15).join("\n");
    if (!SMOKE_TEST) {
      dialog.showErrorBox("My Personal AI could not start", `${err.message}\n\n${tail}`);
    } else {
      console.error("[smoke] backend failed:", err.message, tail);
    }
    stopBackend();
    app.exit(1);
    return;
  }
  createWindow();
  startNotifier();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => app.quit());
app.on("before-quit", () => {
  if (notifyTimer) clearInterval(notifyTimer);
  stopBackend();
});
process.on("exit", stopBackend);
