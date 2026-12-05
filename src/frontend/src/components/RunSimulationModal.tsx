import { useState, type FormEvent } from "react";
import { apmsApi } from "../api/client";
import type { RunTelemetryResponse } from "../api/types";
import { IconPlay } from "./Icons";

export function RunSimulationModal({
  open,
  defaultBackend,
  onClose,
  onRunCompleted,
}: {
  open: boolean;
  defaultBackend: "memory" | "kafka";
  onClose: () => void;
  onRunCompleted: (run: RunTelemetryResponse) => void;
}) {
  const [runId, setRunId] = useState("");
  const [numSessions, setNumSessions] = useState(10);
  const [backend, setBackend] = useState<"memory" | "kafka">(defaultBackend);
  const [reset, setReset] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) {
    return null;
  }

  async function handleSubmit(ev: FormEvent<HTMLFormElement>) {
    ev.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const created = await apmsApi.startRun({
        run_id: runId.trim() ? runId.trim() : null,
        num_sessions: Number(numSessions),
        reset,
        backend,
        execute_sync: true,
        evaluate_after: true,
      });
      onRunCompleted(created);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start simulation run.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Trigger Autonomous Simulation">
      <form className="modal-dialog" onSubmit={handleSubmit}>
        <div className="card-header" style={{ marginBottom: 4 }}>
          <h2 className="card-title">Trigger Autonomous Simulation Run</h2>
          <span className="badge badge-info">READ-ONLY GOVERNANCE</span>
        </div>
        <div className="page-subtitle" style={{ marginTop: 0 }}>
          Launches autonomous multi-agent deliberation and PCT verification across loaded client accounts. Manual trade
          entries remain disabled by architecture.
        </div>

        <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 12 }}>
          <span style={{ color: "var(--text-secondary)" }}>Run Identifier (optional auto-generated if empty)</span>
          <input
            type="text"
            className="control-input mono"
            placeholder="RUN-CTRL-001"
            value={runId}
            onChange={(e) => setRunId(e.target.value)}
          />
        </label>

        <div className="equal-two-col">
          <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 12 }}>
            <span style={{ color: "var(--text-secondary)" }}>Sessions (1 - 500)</span>
            <input
              type="number"
              min={1}
              max={500}
              className="control-input mono"
              value={numSessions}
              onChange={(e) => setNumSessions(Math.max(1, Math.min(500, Number(e.target.value) || 1)))}
            />
          </label>

          <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 12 }}>
            <span style={{ color: "var(--text-secondary)" }}>Event Bus Backend</span>
            <select
              className="control-select mono"
              value={backend}
              onChange={(e) => setBackend(e.target.value === "kafka" ? "kafka" : "memory")}
            >
              <option value="memory">memory</option>
              <option value="kafka">kafka</option>
            </select>
          </label>
        </div>

        <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, color: "var(--text-secondary)" }}>
          <input type="checkbox" checked={reset} onChange={(e) => setReset(e.target.checked)} />
          <span>Reset DB to session-0 baseline before simulating (required if prior runs exist)</span>
        </label>

        {error ? <div className="error-banner">{error}</div> : null}

        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 4 }}>
          <button type="button" className="btn" onClick={onClose} disabled={submitting}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={submitting}>
            <IconPlay />
            <span>{submitting ? "Running Simulation..." : "Execute Run"}</span>
          </button>
        </div>
      </form>
    </div>
  );
}
