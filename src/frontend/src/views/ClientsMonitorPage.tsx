import { useEffect, useMemo, useState } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apmsApi } from "../api/client";
import type { ClientHistoryResponse, ClientPortfolioDetailResponse, ClientSummaryItem } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { APMS_CHART_PALETTE, type ThemeMode } from "../design-system/charts";
import { formatInr, formatPct } from "../utils/format";

export function ClientsMonitorPage({
  theme,
  activeRunId,
}: {
  theme: ThemeMode;
  activeRunId: string | null;
}) {
  const [clients, setClients] = useState<ClientSummaryItem[]>([]);
  const [total, setTotal] = useState(0);
  const [segment, setSegment] = useState("");
  const [riskProfile, setRiskProfile] = useState("");
  const [searchText, setSearchText] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ClientPortfolioDetailResponse | null>(null);
  const [history, setHistory] = useState<ClientHistoryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    apmsApi
      .listClients({
        segment: segment || undefined,
        risk_profile: riskProfile || undefined,
        limit: 100,
        offset: 0,
      })
      .then((res) => {
        if (cancelled) return;
        setClients(res.items);
        setTotal(res.total);
        if (res.items.length > 0 && (!selectedId || !res.items.some((c) => c.client_id === selectedId))) {
          setSelectedId(res.items[0]?.client_id ?? null);
        }
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load clients.");
      });
    return () => {
      cancelled = true;
    };
  }, [segment, riskProfile]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      setHistory(null);
      return;
    }
    let cancelled = false;
    Promise.all([
      apmsApi.getClientPortfolio(selectedId),
      apmsApi.getClientHistory(selectedId, { run_id: activeRunId, start_session: 0, end_session: 500 }),
    ])
      .then(([portRes, histRes]) => {
        if (cancelled) return;
        setDetail(portRes);
        setHistory(histRes);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load client details.");
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId, activeRunId]);

  const segments = useMemo(() => Array.from(new Set(clients.map((c) => c.segment))).sort(), [clients]);
  const riskProfiles = useMemo(() => Array.from(new Set(clients.map((c) => c.risk_profile))).sort(), [clients]);

  const filteredClients = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    if (!q) return clients;
    return clients.filter(
      (c) => c.client_id.toLowerCase().includes(q) || c.client_label.toLowerCase().includes(q)
    );
  }, [clients, searchText]);

  const chartData = useMemo(
    () =>
      (history?.points ?? []).map((pt) => ({
        session: pt.sim_session,
        nav: Number(pt.nav.toFixed(2)),
        drawdownPct: Number((pt.rolling_drawdown * 100).toFixed(3)),
      })),
    [history]
  );

  const allocationRows = useMemo(() => {
    if (!detail) return [];
    const keys = Array.from(
      new Set([...Object.keys(detail.target_weights), ...Object.keys(detail.actual_weights)])
    ).sort();
    return keys.map((assetClass) => ({
      assetClass,
      target: detail.target_weights[assetClass] ?? 0,
      actual: detail.actual_weights[assetClass] ?? 0,
    }));
  }, [detail]);

  const palette = APMS_CHART_PALETTE[theme];

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">Client Portfolio Monitor</h1>
          <p className="page-subtitle">
            Showing {filteredClients.length} of {total} monitored accounts with mandate bounds and NAV trajectory
          </p>
        </div>
        <div className="filter-bar">
          <input
            type="search"
            className="control-input mono"
            placeholder="Search client ID or label"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
          />
          <select className="control-select" value={segment} onChange={(e) => setSegment(e.target.value)}>
            <option value="">All Segments</option>
            {segments.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          <select className="control-select" value={riskProfile} onChange={(e) => setRiskProfile(e.target.value)}>
            <option value="">All Risk Profiles</option>
            {riskProfiles.map((rp) => (
              <option key={rp} value={rp}>
                {rp}
              </option>
            ))}
          </select>
        </div>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}

      <div className="split-pane">
        {/* Left Roster Table */}
        <section className="card" style={{ padding: 0, overflow: "hidden" }}>
          <div style={{ padding: "12px 14px", borderBottom: "1px solid var(--border)", display: "flex", justifyContent: "space-between" }}>
            <h2 className="card-title">Monitored Account Roster</h2>
            <span className="card-meta mono">{filteredClients.length} rows</span>
          </div>
          <div style={{ maxHeight: 740, overflowY: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Client</th>
                  <th>Segment</th>
                  <th>Risk</th>
                  <th className="num">NAV</th>
                  <th className="num">DrwDn</th>
                  <th className="num">Ver</th>
                </tr>
              </thead>
              <tbody>
                {filteredClients.map((c) => (
                  <tr
                    key={c.client_id}
                    className={`clickable${selectedId === c.client_id ? " selected" : ""}`}
                    onClick={() => setSelectedId(c.client_id)}
                  >
                    <td className="mono">{c.client_id}</td>
                    <td>{c.segment}</td>
                    <td className="mono">{c.risk_profile}</td>
                    <td className="num">{formatInr(c.current_nav, true)}</td>
                    <td className="num">{formatPct(c.rolling_drawdown)}</td>
                    <td className="num">v{c.portfolio_version}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* Right Detail Inspector */}
        <section style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          {!detail ? (
            <div className="empty-state">Select a client account row to inspect holdings and trajectory.</div>
          ) : (
            <>
              <div className="card">
                <div className="card-header">
                  <div>
                    <h2 className="card-title">
                      <span className="mono">{detail.client_id}</span> - {detail.client_label}
                    </h2>
                    <div className="card-meta">
                      {detail.segment} | {detail.risk_profile} | Objective: {detail.primary_objective}
                    </div>
                  </div>
                  <div className="filter-bar">
                    <span className="badge mono">Mandate v{detail.mandate_version}</span>
                    <span className="badge mono">Portfolio v{detail.portfolio_version}</span>
                    <StatusBadge label={detail.rolling_drawdown > 0.05 ? "WARNING" : "NOMINAL"} />
                  </div>
                </div>

                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(5, minmax(0, 1fr))",
                    gap: 10,
                    marginTop: 8,
                  }}
                >
                  <div>
                    <div className="kpi-label">NAV</div>
                    <div className="mono tabular" style={{ fontSize: 16, fontWeight: 600 }}>
                      {formatInr(detail.nav)}
                    </div>
                  </div>
                  <div>
                    <div className="kpi-label">Cash Balance</div>
                    <div className="mono tabular" style={{ fontSize: 16, fontWeight: 600 }}>
                      {formatInr(detail.cash_balance)}
                    </div>
                  </div>
                  <div>
                    <div className="kpi-label">Duration</div>
                    <div className="mono tabular" style={{ fontSize: 16, fontWeight: 600 }}>
                      {detail.duration.toFixed(2)}y
                    </div>
                  </div>
                  <div>
                    <div className="kpi-label">Liquidity</div>
                    <div className="mono tabular" style={{ fontSize: 16, fontWeight: 600 }}>
                      {formatPct(detail.liquidity_ratio)}
                    </div>
                  </div>
                  <div>
                    <div className="kpi-label">HHI / DrwDn</div>
                    <div className="mono tabular" style={{ fontSize: 16, fontWeight: 600 }}>
                      {detail.hhi.toFixed(3)} / {formatPct(detail.rolling_drawdown)}
                    </div>
                  </div>
                </div>
              </div>

              <div className="equal-two-col">
                <div className="card">
                  <div className="card-header">
                    <h3 className="card-title">NAV Trajectory</h3>
                    <span className="card-meta mono">{chartData.length} sessions</span>
                  </div>
                  <div style={{ width: "100%", height: 210 }}>
                    <ResponsiveContainer>
                      <LineChart data={chartData} margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
                        <CartesianGrid stroke={palette.grid} strokeDasharray="3 3" vertical={false} />
                        <XAxis dataKey="session" stroke={palette.axisText} fontSize={11} />
                        <YAxis stroke={palette.axisText} fontSize={11} domain={["auto", "auto"]} />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: palette.tooltipBg,
                            borderColor: palette.tooltipBorder,
                            color: palette.tooltipText,
                            fontSize: 12,
                            fontFamily: "var(--font-mono)",
                          }}
                        />
                        <Line type="monotone" dataKey="nav" stroke={palette.primary} strokeWidth={2} dot={false} />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                </div>

                <div className="card">
                  <div className="card-header">
                    <h3 className="card-title">Rolling Drawdown (%)</h3>
                    <span className="card-meta mono">
                      Tolerance {formatPct(Number(detail.mandate_bounds.max_drawdown_tolerance ?? 0))}
                    </span>
                  </div>
                  <div style={{ width: "100%", height: 210 }}>
                    <ResponsiveContainer>
                      <LineChart data={chartData} margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
                        <CartesianGrid stroke={palette.grid} strokeDasharray="3 3" vertical={false} />
                        <XAxis dataKey="session" stroke={palette.axisText} fontSize={11} />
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
                        <Line
                          type="monotone"
                          dataKey="drawdownPct"
                          stroke={palette.critical}
                          strokeWidth={2}
                          dot={false}
                        />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              </div>

              <div className="card">
                <div className="card-header">
                  <h3 className="card-title">Target vs. Actual Asset Weights</h3>
                  <span className="card-meta mono">Drift Tolerance: {formatPct(detail.drift_tolerance)}</span>
                </div>
                {allocationRows.map((row) => (
                  <div key={row.assetClass} className="alloc-row">
                    <span className="mono" style={{ fontSize: 12 }}>
                      {row.assetClass}
                    </span>
                    <div className="alloc-track">
                      <div
                        className="alloc-fill-actual"
                        style={{ width: `${Math.min(100, Math.max(0, row.actual * 100))}%` }}
                      />
                      <div
                        className="alloc-target-marker"
                        style={{ left: `${Math.min(99, Math.max(0, row.target * 100))}%` }}
                        title={`Target ${formatPct(row.target)}`}
                      />
                    </div>
                    <span className="mono tabular" style={{ fontSize: 11, textAlign: "right", color: "var(--text-secondary)" }}>
                      {formatPct(row.actual, 1)} / {formatPct(row.target, 1)}
                    </span>
                  </div>
                ))}
              </div>

              <div className="card" style={{ padding: 0, overflow: "hidden" }}>
                <div style={{ padding: "12px 14px", borderBottom: "1px solid var(--border)", display: "flex", justifyContent: "space-between" }}>
                  <h3 className="card-title">Enriched Portfolio Holdings</h3>
                  <span className="card-meta mono">{detail.holdings.length} positions</span>
                </div>
                <div className="table-wrap" style={{ border: "none", borderRadius: 0 }}>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Instrument</th>
                        <th>Class</th>
                        <th>Sector</th>
                        <th>Rating</th>
                        <th className="num">Qty</th>
                        <th className="num">Dirty Px</th>
                        <th className="num">Market Value</th>
                        <th className="num">Weight</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detail.holdings.map((h) => (
                        <tr key={h.instrument_id}>
                          <td className="mono">{h.instrument_id}</td>
                          <td>{h.asset_class}</td>
                          <td>{h.sector}</td>
                          <td className="mono">{h.credit_rating ?? "NR"}</td>
                          <td className="num">{h.quantity.toFixed(2)}</td>
                          <td className="num">{h.latest_dirty_price.toFixed(2)}</td>
                          <td className="num">{formatInr(h.market_value)}</td>
                          <td className="num">{formatPct(h.weight)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}
        </section>
      </div>
    </>
  );
}
