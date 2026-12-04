"""Append-only, hash-chained Audit Ledger repository and verifier (Deliverable D2.8)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import event, insert, select
from sqlalchemy.orm import Session

from apms.db.models import AuditLedgerRow, utc_now
from apms.governance.schemas import AuditLedgerRecord, compute_audit_record_hash

GENESIS_AUDIT_HASH = "0" * 64
_INSERT_AUDIT_STMT = insert(AuditLedgerRow)


@dataclass(frozen=True)
class AuditChainVerificationResult:
    """Detailed verification outcome across all hash-chained records for a simulation run."""

    valid: bool
    record_count: int
    first_sequence_no: int | None
    head_record_hash: str | None
    broken_sequence_no: int | None = None
    failure_reason: str | None = None


def _is_postgresql(session: Session) -> bool:
    bind = session.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _row_to_record(row: AuditLedgerRow) -> AuditLedgerRecord:
    return AuditLedgerRecord(
        sequence_no=row.sequence_no,
        event_id=row.event_id,
        simulation_run_id=row.simulation_run_id,
        sim_session=row.sim_session,
        sim_date=row.sim_date,
        client_id=row.client_id,
        actor=row.actor,
        event_type=row.event_type,
        event_payload=dict(row.event_payload),
        prev_hash=row.prev_hash,
        record_hash=row.record_hash,
        created_utc=row.created_utc,
    )


class AuditLedger:
    """Strictly append-only repository maintaining SHA-256 hash chains in audit_ledger.

    Exposes zero update or delete methods by architectural design.
    """

    def append(
        self,
        session: Session,
        *,
        simulation_run_id: str,
        sim_session: int,
        sim_date: str,
        actor: str,
        event_type: str,
        payload: Mapping[str, Any],
        client_id: str | None = None,
        event_id: UUID | None = None,
        flush: bool = True,
    ) -> AuditLedgerRecord:
        """Append a single tamper-evident record chained to the previous run record_hash."""
        if not session.info.get("_audit_hooks_installed"):
            session.info["_audit_hooks_installed"] = True
            event.listen(session, "after_commit", lambda s: s.info.pop("_audit_head_hashes", None))
            event.listen(session, "after_rollback", lambda s: s.info.pop("_audit_head_hashes", None))

        head_cache: dict[str, tuple[str, int]] = session.info.setdefault("_audit_head_hashes", {})
        if simulation_run_id in head_cache:
            prev_hash, prev_seq = head_cache[simulation_run_id]
        else:
            last_stmt = (
                select(AuditLedgerRow)
                .where(AuditLedgerRow.simulation_run_id == simulation_run_id)
                .order_by(AuditLedgerRow.sequence_no.desc())
                .limit(1)
            )
            if _is_postgresql(session):
                last_stmt = last_stmt.with_for_update()

            last_row = session.scalar(last_stmt)
            if last_row is not None:
                prev_hash, prev_seq = last_row.record_hash, int(last_row.sequence_no)
            else:
                prev_hash, prev_seq = GENESIS_AUDIT_HASH, 0

        canonical_payload: dict[str, Any] = {
            **dict(payload),
            "simulation_run_id": simulation_run_id,
            "sim_session": sim_session,
            "sim_date": sim_date,
            "client_id": client_id,
            "actor": actor,
            "event_type": event_type,
        }
        rec_hash = compute_audit_record_hash(prev_hash, canonical_payload)
        resolved_event_id = uuid4() if event_id is None else event_id
        created_ts = utc_now()

        head_cache[simulation_run_id] = (rec_hash, prev_seq + 1)
        if not flush:
            session.connection().execute(
                _INSERT_AUDIT_STMT,
                {
                    "event_id": resolved_event_id,
                    "simulation_run_id": simulation_run_id,
                    "sim_session": sim_session,
                    "sim_date": sim_date,
                    "client_id": client_id,
                    "actor": actor,
                    "event_type": event_type,
                    "event_payload": canonical_payload,
                    "prev_hash": prev_hash,
                    "record_hash": rec_hash,
                    "created_utc": created_ts,
                },
            )
            return AuditLedgerRecord(
                sequence_no=max(1, prev_seq + 1),
                event_id=resolved_event_id,
                simulation_run_id=simulation_run_id,
                sim_session=sim_session,
                sim_date=sim_date,
                client_id=client_id,
                actor=actor,
                event_type=event_type,
                event_payload=canonical_payload,
                prev_hash=prev_hash,
                record_hash=rec_hash,
                created_utc=created_ts,
            )

        row = AuditLedgerRow(
            event_id=resolved_event_id,
            simulation_run_id=simulation_run_id,
            sim_session=sim_session,
            sim_date=sim_date,
            client_id=client_id,
            actor=actor,
            event_type=event_type,
            event_payload=canonical_payload,
            prev_hash=prev_hash,
            record_hash=rec_hash,
            created_utc=created_ts,
        )
        session.add(row)
        session.flush()
        return _row_to_record(row)

    def list_records(
        self,
        session: Session,
        simulation_run_id: str,
        *,
        client_id: str | None = None,
    ) -> list[AuditLedgerRecord]:
        """Fetch ordered audit ledger records for one simulation run (optionally client-filtered)."""
        stmt = (
            select(AuditLedgerRow)
            .where(AuditLedgerRow.simulation_run_id == simulation_run_id)
            .order_by(AuditLedgerRow.sequence_no.asc())
        )
        if client_id is not None:
            stmt = stmt.where(AuditLedgerRow.client_id == client_id)
        rows = session.scalars(stmt).all()
        return [_row_to_record(row) for row in rows]

    def verify_chain_detailed(
        self,
        session: Session,
        simulation_run_id: str,
    ) -> AuditChainVerificationResult:
        """Verify genesis anchor, prev_hash continuity, metadata parity, and SHA-256 hashes."""
        rows = session.scalars(
            select(AuditLedgerRow)
            .where(AuditLedgerRow.simulation_run_id == simulation_run_id)
            .order_by(AuditLedgerRow.sequence_no.asc())
        ).all()

        if not rows:
            return AuditChainVerificationResult(
                valid=True,
                record_count=0,
                first_sequence_no=None,
                head_record_hash=None,
            )

        expected_prev = GENESIS_AUDIT_HASH
        prev_seq: int | None = None
        for row in rows:
            if prev_seq is not None and row.sequence_no <= prev_seq:
                return AuditChainVerificationResult(
                    valid=False,
                    record_count=len(rows),
                    first_sequence_no=rows[0].sequence_no,
                    head_record_hash=rows[-1].record_hash,
                    broken_sequence_no=row.sequence_no,
                    failure_reason="NON_MONOTONIC_SEQUENCE_NO",
                )
            if row.prev_hash != expected_prev:
                return AuditChainVerificationResult(
                    valid=False,
                    record_count=len(rows),
                    first_sequence_no=rows[0].sequence_no,
                    head_record_hash=rows[-1].record_hash,
                    broken_sequence_no=row.sequence_no,
                    failure_reason="PREV_HASH_MISMATCH",
                )

            payload = dict(row.event_payload)
            if (
                payload.get("simulation_run_id") != row.simulation_run_id
                or payload.get("sim_session") != row.sim_session
                or payload.get("sim_date") != row.sim_date
                or payload.get("client_id") != row.client_id
                or payload.get("actor") != row.actor
                or payload.get("event_type") != row.event_type
            ):
                return AuditChainVerificationResult(
                    valid=False,
                    record_count=len(rows),
                    first_sequence_no=rows[0].sequence_no,
                    head_record_hash=rows[-1].record_hash,
                    broken_sequence_no=row.sequence_no,
                    failure_reason="METADATA_PAYLOAD_MISMATCH",
                )

            recomputed = compute_audit_record_hash(row.prev_hash, payload)
            if recomputed != row.record_hash:
                return AuditChainVerificationResult(
                    valid=False,
                    record_count=len(rows),
                    first_sequence_no=rows[0].sequence_no,
                    head_record_hash=rows[-1].record_hash,
                    broken_sequence_no=row.sequence_no,
                    failure_reason="RECORD_HASH_MISMATCH",
                )

            expected_prev = row.record_hash
            prev_seq = row.sequence_no

        return AuditChainVerificationResult(
            valid=True,
            record_count=len(rows),
            first_sequence_no=rows[0].sequence_no,
            head_record_hash=rows[-1].record_hash,
        )

    def verify_chain(self, session: Session, simulation_run_id: str) -> bool:
        """Return True iff the entire hash chain for simulation_run_id verifies intact."""
        return self.verify_chain_detailed(session, simulation_run_id).valid


def verify_audit_chain(session: Session, simulation_run_id: str) -> bool:
    """Module-level convenience wrapper verifying audit_ledger cryptographic continuity."""
    return AuditLedger().verify_chain(session, simulation_run_id)


__all__ = [
    "AuditChainVerificationResult",
    "AuditLedger",
    "GENESIS_AUDIT_HASH",
    "verify_audit_chain",
]
