// Preload: the only bridge between the sandboxed renderer and Electron.
// Exposes read-only runtime info, two actions (save a document as PDF, pick a
// folder) and one event (open a page, when a notification is clicked);
// no Node APIs reach the page.
const { contextBridge, ipcRenderer } = require("electron");

const runtime = ipcRenderer.sendSync("pai:get-runtime");

contextBridge.exposeInMainWorld("personalAI", Object.freeze({
  apiBase: runtime?.apiBase ?? null,
  token: runtime?.token ?? null,
  platform: runtime?.platform ?? "unknown",
  versions: runtime?.versions ?? {},
  savePdf: (html, name) => ipcRenderer.invoke("pai:save-pdf", { html, name }),
  pickFolder: () => ipcRenderer.invoke("pai:pick-folder"),
  onNavigate: (callback) => {
    const listener = (_event, path) => {
      if (typeof path === "string" && path.startsWith("/")) callback(path);
    };
    ipcRenderer.on("pai:navigate", listener);
    return () => ipcRenderer.removeListener("pai:navigate", listener);
  },
}));
