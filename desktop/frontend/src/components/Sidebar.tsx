import { NavLink } from "react-router-dom";
import { CURRENT_PHASE, NAV_ITEMS } from "../navigation";
import { useApp } from "../context/AppContext";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";

export function Sidebar() {
  const { profile } = useApp();
  const stats = useApi(() => api.memoryStats(), [], 20_000);
  const pending = stats.data?.by_status.unconfirmed ?? 0;
  const approvals = useApi(() => api.approvals(), [], 5_000);
  const waiting = approvals.data?.length ?? 0;
  return (
    <nav className="sidebar" aria-label="Main">
      <div className="sidebar-brand">
        <div className="brand-mark" aria-hidden>AI</div>
        <div>
          <div className="brand-name">My Personal AI</div>
          <div className="brand-sub">{profile ? profile.display_name : "Local assistant"}</div>
        </div>
      </div>
      <ul className="nav-list">
        {NAV_ITEMS.map((item, i) => {
          const Icon = item.icon;
          const available = item.phase <= CURRENT_PHASE;
          return (
            <li key={item.path}>
              <NavLink
                to={item.path}
                end={item.path === "/"}
                className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}
                title={i < 9 ? `${item.label} (⌘${i + 1})` : `${item.label} (⌘,)`}
              >
                <Icon size={17} aria-hidden />
                <span className="nav-label">{item.label}</span>
                {!available && <span className="nav-phase" title={`Arrives in Phase ${item.phase}`}>P{item.phase}</span>}
                {item.path === "/agents" && waiting > 0 && (
                  <span className="nav-badge nav-badge-alert" title={`${waiting} steps waiting for your OK`}>{waiting}</span>
                )}
                {item.path === "/memory" && pending > 0 && (
                  <span className="nav-badge" title={`${pending} memories awaiting review`}>{pending}</span>
                )}
              </NavLink>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
