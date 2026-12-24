import { Activity } from "lucide-react";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { formatBytes } from "../services/format";
import { Card, ErrorMessage, Spinner, StatusDot } from "./ui";

function Meter({ label, percent, detail }: { label: string; percent: number; detail: string }) {
  return (
    <div className="meter">
      <div className="meter-row">
        <span>{label}</span>
        <span className="muted">{detail}</span>
      </div>
      <div className="meter-track" role="meter" aria-label={label} aria-valuenow={Math.round(percent)} aria-valuemin={0} aria-valuemax={100}>
        <div className="meter-fill" style={{ width: `${Math.min(100, percent)}%` }} />
      </div>
    </div>
  );
}

export function SystemStatusCard() {
  const status = useApi(() => api.systemStatus(), [], 10_000);
  const db = useApi(() => api.databaseHealth(), [], 30_000);
  const s = status.data;

  return (
    <Card title="System status" icon={<Activity size={16} aria-hidden />}>
      {status.error && <ErrorMessage message={status.error} onRetry={status.reload} />}
      {!s && !status.error && <Spinner />}
      {s && (
        <div className="status-grid">
          <div className="status-badges">
            <StatusDot ok label="Backend running" />
            <StatusDot ok={db.data ? db.data.ok : db.error ? false : null}
              label={db.data ? `Database ${db.data.ok ? "healthy" : "integrity problem"}` : db.error ? "Database error" : "Database…"} />
            <StatusDot ok={s.ollama.reachable}
              label={s.ollama.reachable ? `Ollama ${s.ollama.version ?? ""}`.trim() : "Ollama not running"} />
          </div>
          <Meter label="CPU" percent={s.cpu.percent} detail={`${s.cpu.percent.toFixed(0)}% · ${s.cpu.physical_cores} cores`} />
          <Meter label="Memory" percent={s.memory.percent}
            detail={`${formatBytes(s.memory.total_bytes - s.memory.available_bytes)} of ${formatBytes(s.memory.total_bytes)}`} />
          <Meter label="Disk" percent={s.disk.percent} detail={`${formatBytes(s.disk.free_bytes)} free`} />
          <p className="muted small">{s.cpu.model} · macOS {s.os.version} ({s.os.arch})</p>
        </div>
      )}
    </Card>
  );
}
