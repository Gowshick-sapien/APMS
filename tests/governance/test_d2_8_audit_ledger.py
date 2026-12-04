"""Append-only AuditLedger hash-chain and tamper-detection tests (Deliverable D2.8)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from sqlalchemy import text

from apms.db.models import Base
from apms.db.session import create_db_engine, create_session_factory, session_scope
from apms.governance.audit_ledger import GENESIS_AUDIT_HASH, AuditLedger, verify_audit_chain


def _populate_sample_chain(tmp_path: Path, db_name: str) -> tuple[str, Path]:
    db_file = tmp_path / db_name
    engine = create_db_engine(f"sqlite+pysqlite:///{db_file}")
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    ledger = AuditLedger()
    run_id = "RUN-AUDIT-TEST"

    events = [
        ("simulation_engine", "MONITORING_HEARTBEAT", None, {"calm_clients": 50}),
        ("portfolio_manager", "PROPOSAL_SUBMITTED", "CLT-001", {"action": "BUY", "quantity": 50.0}),
        ("challenger", "CHALLENGE_RAISED", "CLT-001", {"severity": "HIGH", "category": "PORTFOLIO"}),
        ("portfolio_manager", "CHALLENGE_RESPONSE", "CLT-001", {"response_type": "ACCEPT", "revised_quantity": 25.0}),
        ("adjudicator", "ADJUDICATION_DECIDED", "CLT-001", {"outcome": "ACCEPT_MODIFIED"}),
        ("compliance_engine", "TRADE_AUTHORIZED", "CLT-001", {"compliance_status": "APPROVED"}),
        ("execution_simulator", "TRADE_EXECUTED", "CLT-001", {"fill_price": 990.5, "realized_pnl": 0.0}),
    ]
    with session_scope(factory) as session:
        for idx, (actor, ev_type, cid, payload) in enumerate(events, start=1):
            ledger.append(
                session,
                simulation_run_id=run_id,
                sim_session=idx,
                sim_date=f"2025-01-{idx:02d}",
                client_id=cid,
                actor=actor,
                event_type=ev_type,
                payload=payload,
            )
    return run_id, db_file


def test_audit_ledger_chain_continuity_and_tamper_detection(tmp_path: Path) -> None:
    run_id, db_file = _populate_sample_chain(tmp_path, "audit_valid.db")
    engine = create_db_engine(f"sqlite+pysqlite:///{db_file}")
    factory = create_session_factory(engine)
    ledger = AuditLedger()

    with session_scope(factory) as session:
        records = ledger.list_records(session, run_id)
        assert len(records) == 7
        assert records[0].prev_hash == GENESIS_AUDIT_HASH
        for i in range(1, len(records)):
            assert records[i].prev_hash == records[i - 1].record_hash
            assert records[i].sequence_no == records[i - 1].sequence_no + 1  # type: ignore[operator]
        assert verify_audit_chain(session, run_id) is True

        # Tamper 1: Modify event_payload via raw SQL on row 3 -> breaks RECORD_HASH_MISMATCH.
        bad_payload = json.dumps({"tampered": True, "simulation_run_id": run_id})
        session.execute(
            text("UPDATE audit_ledger SET event_payload = :p WHERE sequence_no = 3"),
            {"p": bad_payload},
        )
        session.flush()
        det1 = ledger.verify_chain_detailed(session, run_id)
        assert det1.valid is False
        assert det1.broken_sequence_no == 3
        assert verify_audit_chain(session, run_id) is False
        session.rollback()

    with session_scope(factory) as session:
        # Tamper 2: Update metadata column (actor) via raw SQL -> breaks METADATA_PAYLOAD_MISMATCH.
        session.execute(text("UPDATE audit_ledger SET actor = 'spoofed_actor' WHERE sequence_no = 4"))
        session.flush()
        det2 = ledger.verify_chain_detailed(session, run_id)
        assert det2.valid is False
        assert det2.broken_sequence_no == 4
        assert det2.failure_reason == "METADATA_PAYLOAD_MISMATCH"
        session.rollback()

    with session_scope(factory) as session:
        # Tamper 3: Delete middle row (sequence_no = 4) -> breaks PREV_HASH_MISMATCH on row 5.
        session.execute(text("DELETE FROM audit_ledger WHERE sequence_no = 4"))
        session.flush()
        det3 = ledger.verify_chain_detailed(session, run_id)
        assert det3.valid is False
        assert det3.broken_sequence_no == 5
        assert det3.failure_reason == "PREV_HASH_MISMATCH"
        session.rollback()

    with session_scope(factory) as session:
        # Tamper 4: Delete genesis row (sequence_no = 1) -> row 2 violates genesis prev_hash anchor.
        session.execute(text("DELETE FROM audit_ledger WHERE sequence_no = 1"))
        session.flush()
        det4 = ledger.verify_chain_detailed(session, run_id)
        assert det4.valid is False
        assert det4.broken_sequence_no == 2
        assert det4.failure_reason == "PREV_HASH_MISMATCH"
        session.rollback()


def test_audit_ledger_exposes_zero_update_or_delete_methods() -> None:
    public_methods = [name for name in dir(AuditLedger) if not name.startswith("_")]
    forbidden_prefixes = ("update", "delete", "remove", "truncate", "edit", "modify", "purge")
    assert not any(m.lower().startswith(forbidden_prefixes) for m in public_methods)

    tree = ast.parse(Path("src/apms/governance/audit_ledger.py").read_text(encoding="utf-8"))
    mods = [
        *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
        *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
    ]
    assert not any(m.startswith("apms.data.generator") for m in mods)
