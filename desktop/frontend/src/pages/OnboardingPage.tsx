import { useState, type FormEvent } from "react";
import { ShieldCheck } from "lucide-react";
import { ErrorMessage } from "../components/ui";
import { useApp } from "../context/AppContext";

/** First-run setup: asks only for the name the assistant should use. */
export function OnboardingPage() {
  const { saveProfile } = useApp();
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    setError(null);
    try {
      await saveProfile(name);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setSaving(false);
    }
  };

  return (
    <div className="onboarding" data-page="onboarding">
      <div className="titlebar-drag" aria-hidden />
      <form className="onboarding-card" onSubmit={submit}>
        <div className="brand-mark large" aria-hidden>AI</div>
        <h1>Welcome to My Personal AI</h1>
        <p className="muted">
          Your assistant runs entirely on this Mac. Everything you tell it stays in a local database
          that only your user account can read.
        </p>
        <label htmlFor="display-name">What should your assistant call you?</label>
        <input
          id="display-name"
          name="display-name"
          autoFocus
          maxLength={80}
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Your name"
        />
        {error && <ErrorMessage message={error} />}
        <button className="btn btn-primary" type="submit" disabled={!name.trim() || saving}>
          {saving ? "Saving…" : "Get started"}
        </button>
        <p className="muted small privacy-note">
          <ShieldCheck size={14} aria-hidden /> No cloud services. No data leaves your computer.
        </p>
      </form>
    </div>
  );
}
