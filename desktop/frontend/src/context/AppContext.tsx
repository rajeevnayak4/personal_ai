import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "../services/api";
import type { AppSettings, Profile } from "../services/types";

interface AppContextValue {
  settings: AppSettings;
  profile: Profile | null;
  updateSettings: (patch: Partial<AppSettings>) => Promise<void>;
  saveProfile: (name: string) => Promise<void>;
}

const AppContext = createContext<AppContextValue | null>(null);

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used inside <AppProvider>");
  return ctx;
}

/** Applies theme and accent colour to the document root. */
function applyAppearance(settings: AppSettings) {
  const root = document.documentElement;
  const dark =
    settings.theme === "dark" ||
    (settings.theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  root.dataset.theme = dark ? "dark" : "light";
  root.style.setProperty("--accent", settings.accent_color);
}

type LoadState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; settings: AppSettings; profile: Profile | null };

export function AppProvider({ children, fallback, errorView }: {
  children: ReactNode;
  fallback: ReactNode;
  errorView: (message: string, retry: () => void) => ReactNode;
}) {
  const [state, setState] = useState<LoadState>({ status: "loading" });

  const load = useCallback(() => {
    setState({ status: "loading" });
    Promise.all([api.getSettings(), api.getProfile()])
      .then(([settings, { profile }]) => setState({ status: "ready", settings, profile }))
      .catch((e: Error) => setState({ status: "error", message: e.message }));
  }, []);

  useEffect(load, [load]);

  useEffect(() => {
    if (state.status !== "ready") return;
    applyAppearance(state.settings);
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => applyAppearance(state.settings);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [state]);

  const updateSettings = useCallback(async (patch: Partial<AppSettings>) => {
    const settings = await api.updateSettings(patch);
    setState((s) => (s.status === "ready" ? { ...s, settings } : s));
  }, []);

  const saveProfile = useCallback(async (name: string) => {
    const { profile } = await api.saveProfile(name);
    setState((s) => (s.status === "ready" ? { ...s, profile } : s));
  }, []);

  if (state.status === "loading") return <>{fallback}</>;
  if (state.status === "error") return <>{errorView(state.message, load)}</>;

  return (
    <AppContext.Provider value={{ settings: state.settings, profile: state.profile, updateSettings, saveProfile }}>
      {children}
    </AppContext.Provider>
  );
}
