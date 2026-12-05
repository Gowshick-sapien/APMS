import { IconAlertTriangle, IconCheckCircle, IconInfoCircle, IconXCircle } from "./Icons";

export type BadgeTone = "success" | "warning" | "critical" | "info" | "neutral" | "accent";

const STATUS_TONE_MAP: Record<string, BadgeTone> = {
  OK: "success",
  PASS: "success",
  PASSED: "success",
  APPROVED: "success",
  APPROVE: "success",
  ACCEPT: "success",
  COMPLETED: "success",
  VALID: "success",
  NOMINAL: "success",
  CALM: "success",
  LIVE: "success",
  ACCEPT_MODIFIED: "warning",
  DEFER: "warning",
  DEFERRED: "warning",
  REQUIRES_REVISION: "warning",
  ELEVATED_VOLATILITY: "warning",
  STRESSED: "warning",
  RECONNECTING: "warning",
  RUNNING: "info",
  ANALYST_LEVEL_2: "info",
  COUNTERFACTUAL_BASELINE: "accent",
  SYMBOLIC_REPAIRED: "info",
  COUNTERFACTUAL: "info",
  DETERMINISTIC: "accent",
  HOLD: "neutral",
  MEMORY: "info",
  KAFKA: "info",
  REJECT: "critical",
  REJECTED: "critical",
  FAIL: "critical",
  FAILED: "critical",
  BREACH: "critical",
  TAMPERED: "critical",
  CRISIS: "critical",
  DEGRADED: "critical",
};

export function inferStatusTone(status: string): BadgeTone {
  return STATUS_TONE_MAP[status.toUpperCase()] ?? "neutral";
}

export function StatusBadge({
  label,
  tone,
  showIcon = true,
}: {
  label: string;
  tone?: BadgeTone;
  showIcon?: boolean;
}) {
  const resolved = tone ?? inferStatusTone(label);
  const className = resolved === "neutral" ? "badge" : `badge badge-${resolved}`;

  return (
    <span className={className}>
      {showIcon && resolved === "success" ? <IconCheckCircle /> : null}
      {showIcon && resolved === "warning" ? <IconAlertTriangle /> : null}
      {showIcon && resolved === "critical" ? <IconXCircle /> : null}
      {showIcon && (resolved === "info" || resolved === "accent") ? <IconInfoCircle /> : null}
      <span>{label}</span>
    </span>
  );
}
