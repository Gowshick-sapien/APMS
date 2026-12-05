import { useEffect, useState } from "react";
import type {
  AblationResultsResponse,
  ClientAuditTrailResponse,
  ClientHistoryResponse,
  ClientListResponse,
  ClientPortfolioDetailResponse,
  DeliberationDetailResponse,
  DeliberationListResponse,
  EvaluationSummaryResponse,
  GovernanceTradesResponse,
  HealthResponse,
  RunTelemetryResponse,
  ScenarioResultsResponse,
  StartRunRequest,
  StreamEventItem,
} from "./types";

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail.length > 0) {
        detail = body.detail;
      }
    } catch {
      // Ignore non-JSON error body
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) {
    if (val !== undefined && val !== null && val !== "") {
      sp.set(key, String(val));
    }
  }
  const encoded = sp.toString();
  return encoded ? `?${encoded}` : "";
}

export const apmsApi = {
  getHealth: () => requestJson<HealthResponse>("/api/v1/health"),
  listRuns: () => requestJson<RunTelemetryResponse[]>("/api/v1/runs"),
  getRun: (runId: string) => requestJson<RunTelemetryResponse>(`/api/v1/runs/${encodeURIComponent(runId)}`),
  startRun: (payload: StartRunRequest) =>
    requestJson<RunTelemetryResponse>("/api/v1/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  listClients: (params: { segment?: string; risk_profile?: string; limit?: number; offset?: number }) =>
    requestJson<ClientListResponse>(`/api/v1/clients${buildQuery(params)}`),
  getClientPortfolio: (clientId: string) =>
    requestJson<ClientPortfolioDetailResponse>(`/api/v1/clients/${encodeURIComponent(clientId)}/portfolio`),
  getClientHistory: (clientId: string, params: { run_id?: string | null; start_session?: number; end_session?: number }) =>
    requestJson<ClientHistoryResponse>(`/api/v1/clients/${encodeURIComponent(clientId)}/history${buildQuery(params)}`),
  listDeliberations: (params: {
    run_id?: string | null;
    client_id?: string;
    outcome?: string;
    level?: number | string;
    limit?: number;
    offset?: number;
  }) => requestJson<DeliberationListResponse>(`/api/v1/deliberations${buildQuery(params)}`),
  getDeliberation: (delibId: string) =>
    requestJson<DeliberationDetailResponse>(`/api/v1/deliberations/${encodeURIComponent(delibId)}`),
  listGovernanceTrades: (params: {
    run_id?: string | null;
    client_id?: string;
    compliance_status?: string;
    verification_mode?: string;
    limit?: number;
    offset?: number;
  }) => requestJson<GovernanceTradesResponse>(`/api/v1/governance/trades${buildQuery(params)}`),
  listGovernanceRejections: (params: { run_id?: string | null; client_id?: string; limit?: number; offset?: number }) =>
    requestJson<GovernanceTradesResponse>(`/api/v1/governance/rejections${buildQuery(params)}`),
  getAuditTrail: (clientId: string, params: { run_id?: string | null; limit?: number }) =>
    requestJson<ClientAuditTrailResponse>(`/api/v1/audit/${encodeURIComponent(clientId)}${buildQuery(params)}`),
  getEvaluationSummary: (runId?: string | null) =>
    requestJson<EvaluationSummaryResponse>(`/api/v1/evaluation/summary${buildQuery({ run_id: runId })}`),
  getScenarioResults: (runId?: string | null) =>
    requestJson<ScenarioResultsResponse>(`/api/v1/evaluation/scenarios${buildQuery({ run_id: runId })}`),
  getAblationResults: (runId?: string | null) =>
    requestJson<AblationResultsResponse>(`/api/v1/evaluation/ablation${buildQuery({ run_id: runId })}`),
};

const KNOWN_SSE_EVENTS = [
  "STREAM_CONNECTED",
  "HEARTBEAT",
  "SIMULATION_RUN_STARTED",
  "SIMULATION_RUN_COMPLETED",
  "MARKET_TICK",
  "PORTFOLIO_REBALANCED",
  "PROPOSAL_CREATED",
  "DELIBERATION_COMPLETED",
  "TRADE_AUTHORIZED",
  "TRADE_REJECTED",
  "TRADE_EXECUTED",
  "AUDIT_RECORD_APPENDED",
] as const;

export function useTelemetryStream(runId: string | null): {
  connected: boolean;
  events: StreamEventItem[];
} {
  const [connected, setConnected] = useState(false);
  const [events, setEvents] = useState<StreamEventItem[]>([]);

  useEffect(() => {
    const query = buildQuery({ run_id: runId, replay_limit: 15, heartbeat_sec: 15 });
    const source = new EventSource(`/api/v1/stream/events${query}`);

    const pushFrame = (eventName: string, ev: MessageEvent<string>) => {
      if (eventName === "HEARTBEAT") {
        setConnected(true);
        return;
      }
      let parsed: Record<string, unknown> = {};
      try {
        parsed = JSON.parse(ev.data) as Record<string, unknown>;
      } catch {
        parsed = { raw: ev.data };
      }
      const item: StreamEventItem = {
        id: ev.lastEventId || `${eventName}-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
        event: eventName,
        receivedAt: new Date().toISOString().slice(11, 19),
        data: parsed,
      };
      setConnected(true);
      setEvents((prev) => [item, ...prev.filter((p) => p.id !== item.id)].slice(0, 40));
    };

    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);

    const listeners: Array<{ name: string; fn: (e: Event) => void }> = KNOWN_SSE_EVENTS.map((name) => {
      const fn = (e: Event) => pushFrame(name, e as MessageEvent<string>);
      source.addEventListener(name, fn);
      return { name, fn };
    });

    const fallbackMsg = (e: MessageEvent<string>) => pushFrame("MESSAGE", e);
    source.onmessage = fallbackMsg;

    return () => {
      for (const l of listeners) {
        source.removeEventListener(l.name, l.fn);
      }
      source.close();
      setConnected(false);
    };
  }, [runId]);

  return { connected, events };
}
