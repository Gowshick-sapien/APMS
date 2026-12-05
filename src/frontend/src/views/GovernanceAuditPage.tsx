import { Fragment, useEffect, useState } from "react";
import { apmsApi } from "../api/client";
import type { ClientAuditTrailResponse, GovernanceTradeItem } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { formatUsd, shortDigest } from "../utils/format";

type GovTab = "trades" | "rejections" | "audit";

const POLICY_LABELS: Array<{ code: string; name: string }> = [
  { code: "POL-001", name: "Mandate Scope" },
  { code: "POL-002", name: "Cash Floor" },
  { code: "POL-003", name: "Credit Ceiling" },
  { code: "POL-004", name: "Equity Ceiling" },
  { code: "POL-005", name: "Issuer Concentration" },
  { code: "POL-006", name: "Sector Exposure" },
  { code: "POL-007", name: "Liquidity Floor" },
  { code: "POL-008", name: "Duration Bound" },
  { code: "POL-009", name: "Drawdown Guard" },
  { code: "POL-010", name: "Stress Loss Cap" },
  { code: "POL-011", name: "Restricted List" },
  { code: "POL-012", name: "Optimistic Lock" },
];

export function GovernanceAuditPage({ activeRunId }: { activeRunId: string | null }) {
  const [tab, setTab] = useState<GovTab>("trades");
  const [clientFilter, setClientFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [modeFilter, setModeFilter] = useState("");
  const [trades, setTrades] = useState<GovernanceTradeItem[]>([]);
  const [totalTrades, setTotalTrades] = useState(0);
  const [expandedPctId, setExpandedPctId] = useState<string | null>(null);
  const [auditScope, setAuditScope] = useState("ALL");
  const [auditData, setAuditData] = useState<ClientAuditTrailResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    if (tab === "audit") {
      apmsApi
        .getAuditTrail(auditScope.trim() || "ALL", { run_id: activeRunId, limit: 200 })
        .then((res) => {
          if (!cancelled) {
            setAuditData(res);
            setError(null);
          }
        })
        .catch((err) => {
          if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load audit trail.");
        });
      return () => {
        cancelled = true;
      };
    }

    const loader =
      tab === "rejections"
        ? apmsApi.listGovernanceRejections({
            run_id: activeRunId,
            client_id: clientFilter.trim() || undefined,
            limit: 60,
          })
        : apmsApi.listGovernanceTrades({
            run_id: activeRunId,
            client_id: clientFilter.trim() || undefined,
            compliance_status: statusFilter || undefined,
            verification_mode: modeFilter || undefined,
            limit: 60,
          });

    loader
      .then((res) => {
        if (!cancelled) {
          setTrades(res.items);
          setTotalTrades(res.total);
          setError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load governance ledger.");
      });

    return () => {
      cancelled = true;
    };
  }, [tab, activeRunId, clientFilter, statusFilter, modeFilter, auditScope]);

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">Trade Governance &amp; Cryptographic Audit Trail</h1>
          <p className="page-subtitle">
            Deterministic ProofCarryingTrade verification, POL-001 to POL-012 compliance gates, and SHA-256 AuditLedger
          </p>
        </div>
        <div className="filter-bar">
          {tab === "audit" ? (
            <input
              type="text"
              className="control-input mono"
              placeholder="ALL or CL-001"
              value={auditScope}
              onChange={(e) => setAuditScope(e.target.value)}
            />
          ) : (
            <>
              <input
                type="text"
                className="control-input mono"
                placeholder="Client ID"
                value={clientFilter}
                onChange={(e) => setClientFilter(e.target.value)}
              />
              {tab === "trades" ? (
                <>
                  <select
                    className="control-select"
                    value={statusFilter}
                    onChange={(e) => setStatusFilter(e.target.value)}
                  >
                    <option value="">All Statuses</option>
                    <option value="APPROVED">APPROVED</option>
                    <option value="REJECTED">REJECTED</option>
                    <option value="DEFERRED">DEFERRED</option>
                  </select>
                  <select className="control-select" value={modeFilter} onChange={(e) => setModeFilter(e.target.value)}>
                    <option value="">All Modes</option>
                    <option value="ANALYST_LEVEL_2">ANALYST_LEVEL_2</option>
                    <option value="COUNTERFACTUAL_BASELINE">COUNTERFACTUAL_BASELINE</option>
                  </select>
                </>
              ) : null}
            </>
          )}
        </div>
      </div>

      <div className="tab-strip" role="tablist">
        <button
          type="button"
          className={`tab-btn${tab === "trades" ? " active" : ""}`}
          onClick={() => setTab("trades")}
        >
          Proof-Carrying Trades ({totalTrades})
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "rejections" ? " active" : ""}`}
          onClick={() => setTab("rejections")}
        >
          Rejections &amp; Deferrals
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "audit" ? " active" : ""}`}
          onClick={() => setTab("audit")}
        >
          Cryptographic Audit Chain
        </button>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}

      {tab === "audit" ? (
        <section className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="invariant-strip">
            <div className="invariant-items">
              <span className="kpi-label">Chain Scope</span>
              <span className="badge mono">{auditData?.client_id ?? auditScope}</span>
              <span className="mono" style={{ fontSize: 12 }}>
                Run: {auditData?.run_id ?? activeRunId ?? "--"}
              </span>
              <span className="mono" style={{ fontSize: 12 }}>
                Records: {auditData?.records_count ?? 0}
              </span>
            </div>
            <StatusBadge label={auditData?.audit_chain_valid ? "VALID" : "TAMPERED"} />
          </div>

          {!auditData || auditData.items.length === 0 ? (
            <div className="empty-state">No AuditLedger records found for selected scope.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th className="num">Seq</th>
                    <th className="num">Sess</th>
                    <th>Client</th>
                    <th>Actor</th>
                    <th>Event Type</th>
                    <th>Prev Hash</th>
                    <th>Record Hash</th>
                  </tr>
                </thead>
                <tbody>
                  {auditData.items.map((rec) => (
                    <tr key={`${rec.sequence_no}-${rec.event_id}`}>
                      <td className="num">{rec.sequence_no}</td>
                      <td className="num">{rec.sim_session}</td>
                      <td className="mono">{rec.client_id ?? "--"}</td>
                      <td className="mono">{rec.actor}</td>
                      <td>
                        <StatusBadge label={rec.event_type} showIcon={false} />
                      </td>
                      <td className="mono" title={rec.prev_hash}>
                        {shortDigest(rec.prev_hash, 8)}
                      </td>
                      <td className="mono" title={rec.record_hash}>
                        {shortDigest(rec.record_hash, 8)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      ) : trades.length === 0 ? (
        <div className="empty-state">No ProofCarryingTrade records match the selected filters.</div>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>PCT ID</th>
                <th>Client</th>
                <th>Order</th>
                <th className="num">Qty</th>
                <th>Verification Mode</th>
                <th>SHA-256 Digest</th>
                <th>Status</th>
                <th>Execution</th>
              </tr>
            </thead>
            <tbody>
              {trades.map((tr) => {
                const isExpanded = expandedPctId === tr.pct_id;
                const checksByCode = new Map<string, Record<string, unknown>>();
                for (const chk of tr.policy_check_results) {
                  const code = String(chk.rule_id ?? chk.policy_code ?? chk.code ?? "");
                  if (code) checksByCode.set(code, chk);
                }
                return (
                  <Fragment key={tr.pct_id}>
                    <tr
                      className={`clickable${isExpanded ? " selected" : ""}`}
                      onClick={() => setExpandedPctId(isExpanded ? null : tr.pct_id)}
                    >
                      <td className="mono">{shortDigest(tr.pct_id, 8)}</td>
                      <td className="mono">{tr.client_id}</td>
                      <td className="mono">
                        {tr.action} {tr.instrument_id}
                      </td>
                      <td className="num">{tr.quantity.toFixed(2)}</td>
                      <td>
                        <StatusBadge label={tr.suitability_verification_mode} showIcon={false} />
                      </td>
                      <td className="mono" title={tr.payload_sha256}>
                        {shortDigest(tr.payload_sha256, 8)} ({tr.digest_valid === false ? "INVALID" : "OK"})
                      </td>
                      <td>
                        <StatusBadge label={tr.compliance_status} />
                      </td>
                      <td className="mono">
                        {tr.executed
                          ? `EXEC ${formatUsd(tr.fill_price)}`
                          : tr.reason_codes.length > 0
                            ? tr.reason_codes.join(", ")
                            : "NOT_EXECUTED"}
                      </td>
                    </tr>
                    {isExpanded ? (
                      <tr>
                        <td colSpan={8} style={{ background: "var(--surface-secondary)", padding: 12 }}>
                          <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}>
                            <strong style={{ fontSize: 12 }}>
                              POL-001 to POL-012 Policy Gate Matrix (Mandate v{tr.mandate_version} / Portfolio v
                              {tr.portfolio_version})
                            </strong>
                            <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                              Digest {tr.payload_sha256}
                            </span>
                          </div>
                          <div className="pol-grid">
                            {POLICY_LABELS.map((pol) => {
                              const found = checksByCode.get(pol.code);
                              const passed =
                                found !== undefined
                                  ? Boolean(found.passed ?? found.status === "PASS")
                                  : !tr.reason_codes.some((rc) => rc.includes(pol.code));
                              return (
                                <div key={pol.code} className="pol-cell">
                                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                                    <span className="mono" style={{ fontSize: 11, fontWeight: 600 }}>
                                      {pol.code}
                                    </span>
                                    <StatusBadge label={passed ? "PASS" : "FAIL"} />
                                  </div>
                                  <div style={{ fontSize: 11, color: "var(--text-secondary)" }}>{pol.name}</div>
                                </div>
                              );
                            })}
                          </div>
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
