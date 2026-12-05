import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apmsApi } from "../api/client";
import type {
  AblationResultsResponse,
  EvaluationSummaryResponse,
  ScenarioResultsResponse,
} from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { APMS_CHART_PALETTE, type ThemeMode } from "../design-system/charts";
import { formatNumber, formatRawPct } from "../utils/format";

export function EvaluationBenchmarksPage({
  theme,
  activeRunId,
}: {
  theme: ThemeMode;
  activeRunId: string | null;
}) {
  const [summary, setSummary] = useState<EvaluationSummaryResponse | null>(null);
  const [scenarios, setScenarios] = useState<ScenarioResultsResponse | null>(null);
  const [ablation, setAblation] = useState<AblationResultsResponse | null>(null);
  const [selectedScenarioId, setSelectedScenarioId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      apmsApi.getEvaluationSummary(activeRunId),
      apmsApi.getScenarioResults(null),
      apmsApi.getAblationResults(null),
    ])
      .then(([sumRes, scnRes, ablRes]) => {
        if (cancelled) return;
        setSummary(sumRes);
        setScenarios(scnRes);
        setAblation(ablRes);
        if (scnRes.outcomes.length > 0 && !selectedScenarioId) {
          setSelectedScenarioId(String(scnRes.outcomes[0]?.scenario_id ?? ""));
        }
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load evaluation data.");
      });
    return () => {
      cancelled = true;
    };
  }, [activeRunId]);

  const palette = APMS_CHART_PALETTE[theme];

  const benchVariantsObj =
    summary?.benchmark && typeof summary.benchmark.variants === "object"
      ? (summary.benchmark.variants as Record<string, Record<string, unknown>>)
      : {};

  const benchChartData = Object.entries(benchVariantsObj).map(([key, metrics]) => ({
    name: key.replace("CONFIG_", "Cfg "),
    MPI: Number(metrics.mpi_pct ?? 0),
    PRR: Number(metrics.prr_pct ?? 0),
    EscapeRate: Number(metrics.upstream_invalid_escape_rate_pct ?? 0),
  }));

  const normalizedAblations = (ablation?.ablations ?? []).map((entry) => {
    const inner =
      entry.metrics && typeof entry.metrics === "object"
        ? (entry.metrics as Record<string, unknown>)
        : entry;
    return {
      variantId: String(entry.variant_id ?? inner.variant_id ?? entry.ablation_id ?? "UNKNOWN"),
      displayName: String(entry.display_name ?? inner.display_name ?? entry.variant_id ?? "Variant"),
      metrics: inner,
    };
  });

  const selectedScenario = scenarios?.outcomes.find(
    (s) => String(s.scenario_id ?? "") === selectedScenarioId
  );

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">Evaluation, Scenario Oracle &amp; Benchmarks</h1>
          <p className="page-subtitle">
            Track 1/2 quantitative metrics, 24-case deterministic oracle, Config A/B/C benchmarks, and 5-variant ablations
          </p>
        </div>
        <div className="filter-bar">
          <StatusBadge
            label={
              scenarios && scenarios.total_scenarios > 0 && scenarios.failed_count === 0 ? "PASS" : "INFO"
            }
          />
          <span className="badge mono">
            Oracle: {scenarios?.passed_count ?? 0} / {scenarios?.total_scenarios ?? 0} (
            {formatRawPct(scenarios?.pass_rate_pct ?? 0, 1)})
          </span>
          <span className="badge mono">Ablations: {ablation?.variants_count ?? 0} variants</span>
        </div>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}

      {/* Config A / B / C Chart & Track 1/2 Summary */}
      <section className="equal-two-col">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Config A / B / C: MPI, PRR &amp; Escape Rate (%)</h2>
            <span className="card-meta mono">
              Duration:{" "}
              {typeof summary?.benchmark?.total_duration_sec === "number"
                ? `${summary.benchmark.total_duration_sec.toFixed(2)}s`
                : "--"}
            </span>
          </div>
          {benchChartData.length === 0 ? (
            <div className="empty-state">No benchmark variants recorded yet.</div>
          ) : (
            <div style={{ width: "100%", height: 240 }}>
              <ResponsiveContainer>
                <BarChart data={benchChartData} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                  <CartesianGrid stroke={palette.grid} strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="name" stroke={palette.axisText} fontSize={11} />
                  <YAxis stroke={palette.axisText} fontSize={11} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: palette.tooltipBg,
                      borderColor: palette.tooltipBorder,
                      color: palette.tooltipText,
                      fontSize: 12,
                      fontFamily: "var(--font-mono)",
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Bar dataKey="MPI" fill={palette.success} radius={[3, 3, 0, 0]} />
                  <Bar dataKey="PRR" fill={palette.primary} radius={[3, 3, 0, 0]} />
                  <Bar dataKey="EscapeRate" fill={palette.critical} radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Track 1/2 Evaluation &amp; Benchmark Summary</h2>
            <span className="card-meta mono">{summary?.run_id ?? "--"}</span>
          </div>
          {!summary || (summary.reports.length === 0 && Object.keys(benchVariantsObj).length === 0) ? (
            <div className="empty-state">No persisted Track 1/2 reports available.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Profile / Split</th>
                    <th className="num">Sharpe</th>
                    <th className="num">Max DD</th>
                    <th className="num">MPI %</th>
                    <th className="num">Breaches</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.reports.map((rep, i) => (
                    <tr key={`${String(rep.split_tag ?? i)}`}>
                      <td className="mono">{String(rep.split_tag ?? rep.track_name ?? "REPORT")}</td>
                      <td className="num">{formatNumber(rep.sharpe_ratio)}</td>
                      <td className="num">
                        {typeof rep.max_drawdown === "number" ? formatRawPct(rep.max_drawdown * 100) : "--"}
                      </td>
                      <td className="num">{formatRawPct(typeof rep.mpi_pct === "number" ? rep.mpi_pct : null)}</td>
                      <td className="num">{String(rep.compliance_breaches ?? rep.executed_compliance_breaches ?? 0)}</td>
                    </tr>
                  ))}
                  {Object.entries(benchVariantsObj).map(([vKey, v]) => (
                    <tr key={vKey}>
                      <td className="mono">{vKey}</td>
                      <td className="num">{formatNumber(v.sharpe_ratio)}</td>
                      <td className="num">
                        {typeof v.max_drawdown === "number" ? formatRawPct(v.max_drawdown * 100) : "--"}
                      </td>
                      <td className="num">{formatRawPct(typeof v.mpi_pct === "number" ? v.mpi_pct : null)}</td>
                      <td className="num">{String(v.executed_compliance_breaches ?? 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>

      {/* 5-Variant Ablation Matrix */}
      <section className="card">
        <div className="card-header">
          <h2 className="card-title">Controlled PCAP Ablation Matrix</h2>
          <span className="card-meta mono">{normalizedAblations.length} variants</span>
        </div>
        {normalizedAblations.length === 0 ? (
          <div className="empty-state">No ablation matrix rows found.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Variant</th>
                  <th className="num">Breaches</th>
                  <th className="num">Escape %</th>
                  <th className="num">Overlooked %</th>
                  <th className="num">Stale Evd %</th>
                  <th className="num">Sharpe</th>
                  <th className="num">Duration</th>
                </tr>
              </thead>
              <tbody>
                {normalizedAblations.map((ab) => (
                  <tr key={ab.variantId}>
                    <td className="mono">{ab.displayName}</td>
                    <td className="num">
                      {String(ab.metrics.executed_compliance_breaches ?? ab.metrics.compliance_breach_count ?? 0)}
                    </td>
                    <td className="num">
                      {formatRawPct(
                        typeof ab.metrics.upstream_invalid_escape_rate_pct === "number"
                          ? ab.metrics.upstream_invalid_escape_rate_pct
                          : null
                      )}
                    </td>
                    <td className="num">
                      {formatRawPct(
                        typeof ab.metrics.overlooked_risk_trap_rate_pct === "number"
                          ? ab.metrics.overlooked_risk_trap_rate_pct
                          : null
                      )}
                    </td>
                    <td className="num">
                      {formatRawPct(
                        typeof ab.metrics.stale_evidence_escape_rate_pct === "number"
                          ? ab.metrics.stale_evidence_escape_rate_pct
                          : null
                      )}
                    </td>
                    <td className="num">{formatNumber(ab.metrics.sharpe_ratio)}</td>
                    <td className="num">
                      {typeof ab.metrics.duration_sec === "number" ? `${ab.metrics.duration_sec.toFixed(2)}s` : "--"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 24-Case Scenario Oracle Scorecard */}
      <section className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div className="card-header" style={{ marginBottom: 0 }}>
          <h2 className="card-title">Scenario Oracle Scorecard (SCN-001 to SCN-024)</h2>
          <span className="card-meta mono">
            Run {scenarios?.run_id ?? "--"} | Pass Rate {formatRawPct(scenarios?.pass_rate_pct ?? 0, 1)}
          </span>
        </div>
        {!scenarios || scenarios.outcomes.length === 0 ? (
          <div className="empty-state">No Scenario Oracle outcomes recorded.</div>
        ) : (
          <>
            <div className="oracle-grid">
              {scenarios.outcomes.map((scn) => {
                const sid = String(scn.scenario_id ?? "");
                const passed = Boolean(scn.passed);
                return (
                  <button
                    key={sid}
                    type="button"
                    className={`oracle-tile${selectedScenarioId === sid ? " selected" : ""}`}
                    onClick={() => setSelectedScenarioId(sid)}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", width: "100%" }}>
                      <span className="mono" style={{ fontSize: 12, fontWeight: 600 }}>
                        {sid}
                      </span>
                      <StatusBadge label={passed ? "PASS" : "FAIL"} />
                    </div>
                    <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
                      {String(scn.category ?? "SCENARIO")} | {String(scn.observed_verdict ?? scn.observed_outcome ?? "--")}
                    </span>
                  </button>
                );
              })}
            </div>
            {selectedScenario ? (
              <div className="pcap-stage active-stage">
                <div className="pcap-stage-title">
                  <span className="mono">
                    {String(selectedScenario.scenario_id)} ({String(selectedScenario.category ?? "")})
                  </span>
                  <StatusBadge label={selectedScenario.passed ? "PASS" : "FAIL"} />
                </div>
                <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                  {String(selectedScenario.description ?? "")}
                </div>
                <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                  PCAP: {String(selectedScenario.observed_pcap_outcome ?? "--")} (expected{" "}
                  {String(selectedScenario.expected_pcap_outcome ?? "--")}) | Verdict:{" "}
                  {String(selectedScenario.observed_verdict ?? selectedScenario.observed_outcome ?? "--")} (expected{" "}
                  {String(selectedScenario.expected_verdict ?? "--")})
                </div>
              </div>
            ) : null}
          </>
        )}
      </section>
    </>
  );
}
