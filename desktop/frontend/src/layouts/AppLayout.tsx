import { Outlet } from "react-router-dom";
import { Sidebar } from "../components/Sidebar";
import { useKeyboardShortcuts } from "../hooks/useKeyboardShortcuts";

export function AppLayout() {
  useKeyboardShortcuts();
  return (
    <div className="app-shell">
      <div className="titlebar-drag" aria-hidden />
      <Sidebar />
      <main className="content">
        <Outlet />
      </main>
    </div>
  );
}
