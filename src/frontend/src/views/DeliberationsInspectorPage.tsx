import { useEffect, useState } from "react";
import { apmsApi } from "../api/client";
import type { DeliberationDetailResponse, DeliberationSummaryItem } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { formatInr, shortDigest } from "../utils/format";

export function DeliberationsInspectorPage({ activeRunId }: { activeRunId: string | null }) {
  const [items, setItems] = useState<DeliberationSummaryItem[]>([]);
  const [total, setTotal] = useState(0);
  const [outcome, setOutcome] = useState("");
  const [level, setLevel] = useState("");
  const [clientIdFilter, setClientIdFilter] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<DeliberationDetailResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    apmsApi
      .listDeliberations({
        run_id: activeRunId,
        outcome: outcome || undefined,
        level: level || undefined,
        client_id: clientIdFilter.trim() || undefined,
        limit: 60,
        offset: 0,
      })
      .then((res) => {
        if (cancelled) return;
        setItems(res.items);
        setTotal(res.total);
        if (res.items.length > 0 && (!selectedId || !res.items.some((i) => i.deliberation_id === selectedId))) {
          setSelectedId(res.items[0]?.deliberation_id ?? null);
        }
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load deliberations.");
      });
    return () => {
      cancelled = true;
    };
  }, [activeRunId, outcome, level, clientIdFilter]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    apmsApi
      .getDeliberation(selectedId)
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to inspect deliberation trace.");
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">Agent Activity &amp; PCAP Inspector</h1>
          <p className="page-subtitle">
            Stage-by-stage Causal Adversarial Proposal-Challenge-Adjudication protocol traces ({total} records)
          </p>
        </div>
        <div className="filter-bar">
          <input
            type="text"
            className="control-input mono"
            placeholder="Client ID (e.g. CLT-001)"
            value={clientIdFilter}
            onChange={(e) => setClientIdFilter(e.target.value)}
          />
          <select className="control-select" value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            <option value="">All Outcomes</option>
            <option value="ACCEPT">ACCEPT</option>
            <option value="ACCEPT_MODIFIED">ACCEPT_MODIFIED</option>
            <option value="REJECT">REJECT</option>
            <option value="DEFER">DEFER</option>
            <option value="HOLD">HOLD</option>
          </select>
          <select className="control-select" value={level} onChange={(e) => setLevel(e.target.value)}>
            <option value="">All Levels</option>
            <option value="1">Level 1 (Fast)</option>
            <option value="2">Level 2 (Full Challenge)</option>
          </select>
        </div>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}

      <div className="split-pane">
        <section className="card" style={{ padding: 0, overflow: "hidden" }}>
          <div style={{ padding: "12px 14px", borderBottom: "1px solid var(--border)", display: "flex", justifyContent: "space-between" }}>
            <h2 className="card-title">Deliberation Ledger</h2>
            <span className="card-meta mono">{items.length} loaded</span>
          </div>
          {items.length === 0 ? (
            <div className="empty-state" style={{ margin: 12 }}>
              No deliberation traces match active filters.
            </div>
          ) : (
            <div style={{ maxHeight: 740, overflowY: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th className="num">Sess</th>
                    <th>Client</th>
                    <th>Lvl</th>
                    <th>Outcome</th>
                    <th className="num">Prop / Chlg</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => (
                    <tr
                      key={item.deliberation_id}
                      className={`clickable${selectedId === item.deliberation_id ? " selected" : ""}`}
                      onClick={() => setSelectedId(item.deliberation_id)}
                    >
                      <td className="num">{item.sim_session}</td>
                      <td className="mono">{item.client_id}</td>
                      <td className="mono">L{item.deliberation_level}</td>
                      <td>
                        <StatusBadge label={item.outcome} />
                      </td>
                      <td className="num">
                        {item.proposal_count} / {item.challenge_count}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {!detail ? (
            <div className="empty-state">Select a deliberation row to inspect its 6-stage causal trace.</div>
          ) : (
            <>
              <div className="card-header" style={{ marginBottom: 0 }}>
                <div>
                  <h2 className="card-title mono">DELIB {shortDigest(detail.deliberation_id, 8)}</h2>
                  <div className="card-meta mono">
                    Client {detail.client_id} | Session {detail.sim_session} | Mandate v{detail.mandate_version} |{" "}
                    Level {detail.deliberation_level}
                  </div>
                </div>
                <StatusBadge label={detail.outcome} />
              </div>

              <div className="filter-bar">
                {detail.trigger_codes.map((tc) => (
                  <span key={tc} className="badge mono">
                    {tc}
                  </span>
                ))}
              </div>

              {/* Stage 1: Proposals */}
              <div className="pcap-stage active-stage">
                <div className="pcap-stage-title">
                  <span>1. Portfolio Manager Proposal Versions</span>
                  <span className="badge mono">{detail.proposals.length} versions</span>
                </div>
                {detail.proposals.map((p) => (
                  <div key={String(p.proposal_id)} className="mono" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                    v{String(p.version)}: {String(p.action)} {String(p.quantity)} {String(p.instrument_id)} @{" "}
                    {formatInr(typeof p.estimated_price === "number" ? p.estimated_price : Number(p.estimated_price ?? 0))}
                  </div>
                ))}
              </div>

              {/* Stage 2: Challenges */}
              <div className="pcap-stage">
                <div className="pcap-stage-title">
                  <span>2. Challenger Findings &amp; Severity</span>
                  <span className="badge mono">{detail.challenges.length} findings</span>
                </div>
                {detail.challenges.length === 0 ? (
                  <div className="card-meta">No adversarial challenges raised (Level 1 fast pass).</div>
                ) : (
                  detail.challenges.map((c) => (
                    <div key={String(c.challenge_id)} style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 12 }}>
                      <StatusBadge label={String(c.severity ?? "INFO")} />
                      <span className="mono">{String(c.category)}</span>
                      <span style={{ color: "var(--text-secondary)" }}>
                        Recommended: {String(c.recommended_action ?? "--")}
                      </span>
                    </div>
                  ))
                )}
              </div>

              {/* Stage 3: Responses */}
              <div className="pcap-stage">
                <div className="pcap-stage-title">
                  <span>3. PM Rebuttal / Modification Responses</span>
                  <span className="badge mono">{detail.responses.length} responses</span>
                </div>
                {detail.responses.length === 0 ? (
                  <div className="card-meta">No PM responses required.</div>
                ) : (
                  detail.responses.map((r, idx) => (
                    <div key={`${String(r.challenge_id)}-${idx}`} className="mono" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                      Type: {String(r.response_type)} | Unresolved: {String(r.unresolved)}
                    </div>
                  ))
                )}
              </div>

              {/* Stage 4: Evidence & Claims */}
              <div className="pcap-stage">
                <div className="pcap-stage-title">
                  <span>4. Grounded Evidence &amp; Claim Scores</span>
                  <span className="badge mono">
                    {detail.evidence_records.length} evd / {detail.claim_assessments.length} claims
                  </span>
                </div>
                {detail.claim_assessments.slice(0, 6).map((ca) => (
                  <div key={String(ca.claim_id)} style={{ display: "flex", justifyContent: "space-between", fontSize: 12 }}>
                    <span className="mono">
                      {String(ca.claim_id)} ({String(ca.source_agent)})
                    </span>
                    <span className="mono tabular">
                      Score {Number(ca.evidence_score ?? 0).toFixed(3)} | {ca.accepted ? "ACCEPTED" : "REJECTED"}
                    </span>
                  </div>
                ))}
              </div>

              {/* Stage 5: Counterfactual */}
              <div className="pcap-stage">
                <div className="pcap-stage-title">
                  <span>5. Counterfactual Pre/Post Risk Verification</span>
                  <StatusBadge label={detail.counterfactual_v2 || detail.counterfactual_v1 ? "COUNTERFACTUAL" : "SKIPPED"} />
                </div>
                <pre
                  className="mono"
                  style={{
                    margin: 0,
                    fontSize: 11,
                    color: "var(--text-secondary)",
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-word",
                  }}
                >
                  {JSON.stringify(
                    {
                      v1: detail.counterfactual_v1 ?? null,
                      v2: detail.counterfactual_v2 ?? null,
                      suitability: detail.suitability_report ?? null,
                    },
                    null,
                    2
                  )}
                </pre>
              </div>

              {/* Stage 6: Adjudication */}
              <div className="pcap-stage active-stage">
                <div className="pcap-stage-title">
                  <span>6. Final Adjudication Verdict</span>
                  <StatusBadge label={String(detail.adjudication?.outcome ?? detail.outcome)} />
                </div>
                <div style={{ fontSize: 13, color: "var(--text-primary)" }}>
                  {String(detail.adjudication?.decision_rationale ?? "No rationale string attached.")}
                </div>
              </div>
            </>
          )}
        </section>
      </div>
    </>
  );
}
