import { useCallback, useEffect, useState } from "react";
import { apmsApi, useTelemetryStream } from "./api/client";
import type { HealthResponse, RunTelemetryResponse } from "./api/types";
import { LayoutShell, type RouteKey } from "./components/LayoutShell";
import { RunSimulationModal } from "./components/RunSimulationModal";
import type { ThemeMode } from "./design-system/charts";
import { ClientsMonitorPage } from "./views/ClientsMonitorPage";
import { DeliberationsInspectorPage } from "./views/DeliberationsInspectorPage";
import { EvaluationBenchmarksPage } from "./views/EvaluationBenchmarksPage";
import { GovernanceAuditPage } from "./views/GovernanceAuditPage";
import { SystemOverviewPage } from "./views/SystemOverviewPage";

function resolveRouteKey(pathname: string): RouteKey {
  if (pathname.startsWith("/clients")) return "clients";
  if (pathname.startsWith("/deliberations")) return "deliberations";
  if (pathname.startsWith("/governance")) return "governance";
  if (pathname.startsWith("/evaluation")) return "evaluation";
  return "overview";
}

function readInitialTheme(): ThemeMode {
  try {
    const stored = window.localStorage.getItem("apms_theme");
    return stored === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

export function App() {
  const [pathname, setPathname] = useState<string>(() => window.location.pathname || "/");
  const [theme, setTheme] = useState<ThemeMode>(readInitialTheme);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [runs, setRuns] = useState<RunTelemetryResponse[]>([]);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [runModalOpen, setRunModalOpen] = useState(false);

  const route = resolveRouteKey(pathname);
  const activeRun = runs.find((r) => r.run_id === activeRunId) ?? runs[0] ?? null;
  const stream = useTelemetryStream(activeRunId);

  const refreshTelemetry = useCallback(async (preferRunId?: string | null) => {
    const [h, rList] = await Promise.all([apmsApi.getHealth(), apmsApi.listRuns()]);
    setHealth(h);
    setRuns(rList);
    setActiveRunId((prev) => {
      if (preferRunId && rList.some((r) => r.run_id === preferRunId)) {
        return preferRunId;
      }
      if (prev && rList.some((r) => r.run_id === prev)) {
        return prev;
      }
      if (h.latest_run_id && rList.some((r) => r.run_id === h.latest_run_id)) {
        return h.latest_run_id;
      }
      const primary = rList.find(
        (r) => !r.run_id.endsWith("-ORACLE") && !r.run_id.endsWith("-BENCH") && !r.run_id.endsWith("-ABL")
      );
      return primary?.run_id ?? rList[0]?.run_id ?? null;
    });
  }, []);

  useEffect(() => {
    refreshTelemetry().catch(() => {
      // Errors surfaced gracefully inside individual view panels or status badges
    });
  }, [refreshTelemetry]);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      window.localStorage.setItem("apms_theme", theme);
    } catch {
      // Ignore storage access failure in restricted environments
    }
  }, [theme]);

  useEffect(() => {
    const onPopState = () => setPathname(window.location.pathname || "/");
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const navigate = useCallback((path: string) => {
    if (window.location.pathname !== path) {
      window.history.pushState({}, "", path);
      setPathname(path);
    }
  }, []);

  return (
    <>
      <LayoutShell
        route={route}
        onNavigate={navigate}
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
        health={health}
        runs={runs}
        activeRunId={activeRunId}
        onSelectRun={(rid) => setActiveRunId(rid || null)}
        activeRun={activeRun}
        sseConnected={stream.connected}
        onOpenRunModal={() => setRunModalOpen(true)}
      >
        {route === "overview" ? (
          <SystemOverviewPage
            theme={theme}
            health={health}
            activeRun={activeRun}
            sseConnected={stream.connected}
            streamEvents={stream.events}
          />
        ) : null}
        {route === "clients" ? <ClientsMonitorPage theme={theme} activeRunId={activeRunId} /> : null}
        {route === "deliberations" ? <DeliberationsInspectorPage activeRunId={activeRunId} /> : null}
        {route === "governance" ? <GovernanceAuditPage activeRunId={activeRunId} /> : null}
        {route === "evaluation" ? <EvaluationBenchmarksPage theme={theme} activeRunId={activeRunId} /> : null}
      </LayoutShell>

      <RunSimulationModal
        open={runModalOpen}
        defaultBackend={health?.event_bus_backend ?? "memory"}
        onClose={() => setRunModalOpen(false)}
        onRunCompleted={(created) => {
          refreshTelemetry(created.run_id).catch(() => undefined);
        }}
      />
    </>
  );
}

export default App;
