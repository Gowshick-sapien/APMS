import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apmsApi } from "../api/client";
import type { EvaluationSummaryResponse, HealthResponse, RunTelemetryResponse, StreamEventItem } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { APMS_CHART_PALETTE, type ThemeMode } from "../design-system/charts";
import { formatRawPct, formatUsd } from "../utils/format";

export function SystemOverviewPage({
  theme,
  health,
  activeRun,
  sseConnected,
  streamEvents,
}: {
  theme: ThemeMode;
  health: HealthResponse | null;
  activeRun: RunTelemetryResponse | null;
  sseConnected: boolean;
  streamEvents: StreamEventItem[];
}) {
  const [evalSummary, setEvalSummary] = useState<EvaluationSummaryResponse | null>(null);

  useEffect(() => {
    let cancelled = false;
    apmsApi
      .getEvaluationSummary(activeRun?.run_id)
      .then((res) => {
        if (!cancelled) {
          setEvalSummary(res);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setEvalSummary(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activeRun?.run_id]);

  const palette = APMS_CHART_PALETTE[theme];
  const fullReport = evalSummary?.reports.find((r) => String(r.split_tag ?? "").startsWith("FULL")) ?? null;

  const totalExec = activeRun?.total_executed_trades ?? 0;
  const totalRejDef = activeRun?.total_rejected_or_deferred ?? 0;
  const delibTotal = activeRun?.deliberations_count ?? 0;
  const noOp = Math.max(0, delibTotal - totalExec - totalRejDef);

  const outcomeData = [
    { label: "Executed", count: totalExec, fill: palette.success },
    { label: "Rej / Defer", count: totalRejDef, fill: palette.critical },
    { label: "Hold / No-Op", count: noOp, fill: palette.primary },
  ];

  const driftOk = (activeRun?.max_nav_conservation_error ?? 0) < 1e-4;
  const breachesOk = (activeRun?.compliance_breaches ?? 0) === 0;
  const unsuitableOk = (activeRun?.unsuitable_trades ?? 0) === 0;
  const bypassOk = (activeRun?.authorization_bypasses ?? 0) === 0;
  const chainOk = activeRun?.audit_chain_valid ?? true;

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">System Overview</h1>
          <p className="page-subtitle">
            Autonomous multi-agent portfolio governance state across {health?.clients_count ?? 50} monitored accounts
          </p>
        </div>
        <div className="filter-bar">
          <StatusBadge label={health?.status === "ok" ? "NOMINAL" : "DEGRADED"} />
          <span className="badge mono">DB: {health?.db_connected ? "CONNECTED" : "OFFLINE"}</span>
          <span className="badge mono">BUS: {(health?.event_bus_backend ?? "memory").toUpperCase()}</span>
        </div>
      </div>

      {/* Safety Invariant Status Panel */}
      <section className="invariant-strip" aria-label="Safety Invariant Status Panel">
        <div className="invariant-items">
          <span className="kpi-label" style={{ marginRight: 4 }}>
            Safety Invariants
          </span>
          <span className="invariant-item">
            <StatusBadge label={breachesOk ? "PASS" : "BREACH"} />
            <span className="mono tabular">Compliance Breaches: {activeRun?.compliance_breaches ?? 0}</span>
          </span>
          <span className="invariant-item">
            <StatusBadge label={unsuitableOk ? "PASS" : "FAIL"} />
            <span className="mono tabular">Unsuitable Trades: {activeRun?.unsuitable_trades ?? 0}</span>
          </span>
          <span className="invariant-item">
            <StatusBadge label={bypassOk ? "PASS" : "FAIL"} />
            <span className="mono tabular">Auth Bypasses: {activeRun?.authorization_bypasses ?? 0}</span>
          </span>
          <span className="invariant-item">
            <StatusBadge label={driftOk ? "PASS" : "FAIL"} />
            <span className="mono tabular">
              NAV Drift: {(activeRun?.max_nav_conservation_error ?? 0).toExponential(2)}
            </span>
          </span>
        </div>
        <div className="invariant-item">
          <span style={{ color: "var(--text-muted)" }}>Audit Chain</span>
          <StatusBadge label={chainOk ? "VALID" : "TAMPERED"} />
        </div>
      </section>

      {/* Primary KPI Grid */}
      <section className="kpi-grid">
        <div className="kpi-card">
          <span className="kpi-label">Total AUM ({health?.clients_count ?? 50} Accts)</span>
          <span className="kpi-value">{formatUsd(activeRun?.total_aum, true)}</span>
          <span className="kpi-sub mono">{formatUsd(activeRun?.total_aum)}</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Session Clock &amp; Regime</span>
          <span className="kpi-value">
            {activeRun ? `${activeRun.sessions_executed} / ${activeRun.latest_sim_session}` : "--"}
          </span>
          <span className="kpi-sub">
            Regime: <strong className="mono">{activeRun?.latest_regime ?? "UNKNOWN"}</strong>
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Executed Trades</span>
          <span className="kpi-value">{totalExec.toLocaleString()}</span>
          <span className="kpi-sub">Rejected / Deferred: {totalRejDef.toLocaleString()}</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">PCAP Deliberations</span>
          <span className="kpi-value">{delibTotal.toLocaleString()}</span>
          <span className="kpi-sub">
            MPI: {formatRawPct(typeof fullReport?.mpi_pct === "number" ? fullReport.mpi_pct : null)} | PRR:{" "}
            {formatRawPct(typeof fullReport?.prr_pct === "number" ? fullReport.prr_pct : null)}
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Simulation Duration</span>
          <span className="kpi-value">{activeRun ? `${activeRun.execution_duration_sec.toFixed(2)}s` : "--"}</span>
          <span className="kpi-sub mono">Seed {activeRun?.seed ?? 42} | {activeRun?.status ?? "IDLE"}</span>
        </div>
      </section>

      {/* Telemetry Chart & Live SSE Stream */}
      <section className="two-col-grid">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Deliberation Verdict &amp; Execution Breakdown</h2>
            <span className="card-meta mono">{activeRun?.run_id ?? "No Active Run"}</span>
          </div>
          <div style={{ width: "100%", height: 260 }}>
            <ResponsiveContainer>
              <BarChart data={outcomeData} margin={{ top: 10, right: 16, left: 0, bottom: 8 }}>
                <CartesianGrid stroke={palette.grid} strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" stroke={palette.axisText} fontSize={12} />
                <YAxis stroke={palette.axisText} fontSize={12} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: palette.tooltipBg,
                    borderColor: palette.tooltipBorder,
                    color: palette.tooltipText,
                    fontSize: 12,
                    fontFamily: "var(--font-mono)",
                  }}
                />
                <Bar dataKey="count" radius={[4, 4, 0, 0]} maxBarSize={68}>
                  {outcomeData.map((entry) => (
                    <Cell key={entry.label} fill={entry.fill} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="table-wrap" style={{ marginTop: 12 }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Run Metric</th>
                  <th className="num">Value</th>
                  <th>Run Metric</th>
                  <th className="num">Value</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Active Run ID</td>
                  <td className="num">{activeRun?.run_id ?? "--"}</td>
                  <td>Transport Backend</td>
                  <td className="num">{(activeRun?.event_bus_backend ?? "memory").toUpperCase()}</td>
                </tr>
                <tr>
                  <td>Sessions Executed</td>
                  <td className="num">{activeRun?.sessions_executed ?? 0}</td>
                  <td>Evaluated Sharpe</td>
                  <td className="num">
                    {typeof fullReport?.sharpe_ratio === "number" ? fullReport.sharpe_ratio.toFixed(4) : "--"}
                  </td>
                </tr>
                <tr>
                  <td>Evaluated Max DD</td>
                  <td className="num">
                    {typeof fullReport?.max_drawdown === "number"
                      ? formatRawPct(fullReport.max_drawdown * 100)
                      : "--"}
                  </td>
                  <td>Audit Chain Valid</td>
                  <td className="num">{chainOk ? "TRUE" : "FALSE"}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Live SSE Event Stream</h2>
            <StatusBadge label={sseConnected ? "LIVE" : "RECONNECTING"} />
          </div>
          {streamEvents.length === 0 ? (
            <div className="empty-state">Waiting for telemetry frames on /api/v1/stream/events.</div>
          ) : (
            <div className="sse-feed-list">
              {streamEvents.map((ev) => (
                <div key={ev.id} className="sse-feed-item">
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <StatusBadge label={ev.event} showIcon={false} />
                    <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                      {ev.receivedAt} UTC
                    </span>
                  </div>
                  <div className="mono" style={{ fontSize: 11, color: "var(--text-secondary)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {typeof ev.data.client_id === "string" ? `${ev.data.client_id} | ` : ""}
                    {JSON.stringify(ev.data.payload ?? ev.data)}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>
    </>
  );
}
