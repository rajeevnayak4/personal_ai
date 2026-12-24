import { useEffect } from "react";
import { HashRouter, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { ErrorMessage, Spinner } from "./components/ui";
import { AppProvider, useApp } from "./context/AppContext";
import { AppLayout } from "./layouts/AppLayout";
import { NAV_ITEMS } from "./navigation";
import { AgentsPage } from "./pages/AgentsPage";
import { ChatPage } from "./pages/ChatPage";
import { DashboardPage } from "./pages/DashboardPage";
import { DeveloperPage } from "./pages/DeveloperPage";
import { DocumentsPage } from "./pages/DocumentsPage";
import { KnowledgePage } from "./pages/KnowledgePage";
import { MemoryPage } from "./pages/MemoryPage";
import { ModelsPage } from "./pages/ModelsPage";
import { OnboardingPage } from "./pages/OnboardingPage";
import { PlannedPage } from "./pages/PlannedPage";
import { ProjectsPage } from "./pages/ProjectsPage";
import { SettingsPage } from "./pages/SettingsPage";
import { TasksPage } from "./pages/TasksPage";

const BUILT_PAGES: Record<string, () => React.JSX.Element> = {
  "/": DashboardPage,
  "/chat": ChatPage,
  "/memory": MemoryPage,
  "/knowledge": KnowledgePage,
  "/documents": DocumentsPage,
  "/tasks": TasksPage,
  "/projects": ProjectsPage,
  "/agents": AgentsPage,
  "/developer": DeveloperPage,
  "/settings": SettingsPage,
};

function Routed() {
  const { profile } = useApp();
  const navigate = useNavigate();
  // A clicked reminder notification opens its page.
  useEffect(() => window.personalAI?.onNavigate?.((path) => navigate(path)), [navigate]);
  if (!profile) return <OnboardingPage />;
  return (
    <Routes>
      <Route element={<AppLayout />}>
        {NAV_ITEMS.map((item) => {
          const Page = BUILT_PAGES[item.path];
          return (
            <Route key={item.path} path={item.path}
              element={Page ? <Page /> : <PlannedPage item={item} />} />
          );
        })}
        <Route path="/chat/:id" element={<ChatPage />} />
        <Route path="/knowledge/:id" element={<KnowledgePage />} />
        <Route path="/documents/:id" element={<DocumentsPage />} />
        <Route path="/projects/:id" element={<ProjectsPage />} />
        <Route path="/agents/:id" element={<AgentsPage />} />
        <Route path="/settings/models" element={<ModelsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

function StartupError({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className="startup" data-page="startup-error">
      <h1>My Personal AI could not load</h1>
      <ErrorMessage message={message} onRetry={retry} />
    </div>
  );
}

export function App() {
  return (
    <HashRouter>
      <AppProvider
        fallback={<div className="startup"><Spinner label="Starting…" /></div>}
        errorView={(message, retry) => <StartupError message={message} retry={retry} />}
      >
        <Routed />
      </AppProvider>
    </HashRouter>
  );
}
