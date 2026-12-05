import { useState, type ReactNode } from "react";
import type { ThemeMode } from "../design-system/charts";
import type { HealthResponse, RunTelemetryResponse } from "../api/types";
import {
  IconClients,
  IconDeliberations,
  IconEvaluation,
  IconGovernance,
  IconLock,
  IconMenu,
  IconMoon,
  IconOverview,
  IconPlay,
  IconSun,
} from "./Icons";
import { StatusBadge } from "./StatusBadge";

export type RouteKey = "overview" | "clients" | "deliberations" | "governance" | "evaluation";

const NAV_ITEMS: Array<{ key: RouteKey; path: string; label: string }> = [
  { key: "overview", path: "/", label: "System Overview" },
  { key: "clients", path: "/clients", label: "Client Monitor" },
  { key: "deliberations", path: "/deliberations", label: "PCAP Inspector" },
  { key: "governance", path: "/governance", label: "Governance & Audit" },
  { key: "evaluation", path: "/evaluation", label: "Evaluation & Bench" },
];

function renderNavIcon(key: RouteKey) {
  switch (key) {
    case "overview":
      return <IconOverview />;
    case "clients":
      return <IconClients />;
    case "deliberations":
      return <IconDeliberations />;
    case "governance":
      return <IconGovernance />;
    case "evaluation":
      return <IconEvaluation />;
  }
}

export function LayoutShell({
  route,
  onNavigate,
  theme,
  onToggleTheme,
  health,
  runs,
  activeRunId,
  onSelectRun,
  activeRun,
  sseConnected,
  onOpenRunModal,
  children,
}: {
  route: RouteKey;
  onNavigate: (path: string) => void;
  theme: ThemeMode;
  onToggleTheme: () => void;
  health: HealthResponse | null;
  runs: RunTelemetryResponse[];
  activeRunId: string | null;
  onSelectRun: (runId: string) => void;
  activeRun: RunTelemetryResponse | null;
  sseConnected: boolean;
  onOpenRunModal: () => void;
  children: ReactNode;
}) {
  const [collapsed, setCollapsed] = useState(false);

  return (
    <div className="app-shell">
      <aside className={`sidebar-rail${collapsed ? " collapsed" : ""}`} aria-label="Primary Navigation">
        <div className="sidebar-brand">
          <span className="sidebar-brand-mark">AP</span>
          {collapsed ? null : <span>APMS Control Tower</span>}
        </div>
        <nav className="sidebar-nav">
          {NAV_ITEMS.map((item) => {
            const active = route === item.key;
            return (
              <a
                key={item.key}
                href={item.path}
                className={`nav-link${active ? " active" : ""}`}
                title={item.label}
                onClick={(e) => {
                  e.preventDefault();
                  onNavigate(item.path);
                }}
              >
                {renderNavIcon(item.key)}
                {collapsed ? null : <span>{item.label}</span>}
              </a>
            );
          })}
        </nav>
        <div className="sidebar-footer mono">{collapsed ? "v1.0" : `Policy ${health?.policy_version ?? "v1.0"} | Schema ${health?.data_schema_version ?? "v1.0"}`}</div>
      </aside>

      <div className="main-column">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="btn btn-icon"
              aria-label="Toggle Navigation Rail"
              onClick={() => setCollapsed((c) => !c)}
            >
              <IconMenu />
            </button>
            <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
              <span style={{ color: "var(--text-muted)" }}>Run</span>
              <select
                className="control-select mono"
                aria-label="Select Simulation Run"
                value={activeRunId ?? ""}
                onChange={(e) => onSelectRun(e.target.value)}
              >
                {runs.length === 0 ? <option value="">No persisted runs</option> : null}
                {runs.map((r) => (
                  <option key={r.run_id} value={r.run_id}>
                    {r.run_id} ({r.sessions_executed}s)
                  </option>
                ))}
              </select>
            </label>
            {activeRun ? (
              <>
                <span className="badge mono">Session {activeRun.sessions_executed}</span>
                <StatusBadge label={activeRun.latest_regime} />
              </>
            ) : null}
          </div>

          <div className="topbar-right">
            <StatusBadge label={(health?.event_bus_backend ?? "memory").toUpperCase()} showIcon={false} />
            <StatusBadge label={sseConnected ? "LIVE" : "RECONNECTING"} />
            <span className="badge badge-neutral" title="Manual order entry is architecturally disabled">
              <IconLock />
              <span>READ-ONLY</span>
            </span>
            <button type="button" className="btn btn-primary" onClick={onOpenRunModal}>
              <IconPlay />
              <span>Run Sim</span>
            </button>
            <button
              type="button"
              className="btn btn-icon"
              aria-label="Toggle Light/Dark Theme"
              title={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
              onClick={onToggleTheme}
            >
              {theme === "dark" ? <IconSun /> : <IconMoon />}
            </button>
          </div>
        </header>

        <main className="view-body">{children}</main>
      </div>
    </div>
  );
}
