"""Zero-trust Compliance Gate independently verifying PCTs and POL-001..POL-012 (D2.7)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from apms.config import Settings, get_settings
from apms.data.repositories.client_repo import ClientRepository
from apms.data.repositories.market_repo import MarketRepository
from apms.data.repositories.portfolio_repo import PortfolioRepository
from apms.db.models import (
    AuditLedgerRow,
    ComplianceCheckRow,
    OutboxEventRow,
    ProofCarryingTradeRow,
    utc_now,
)
from apms.financial.portfolio import PortfolioValuator
from apms.governance.authorization import AuthorizationEngine
from apms.governance.counterfactual import CounterfactualEvaluator
from apms.governance.policies import (
    PolicyEvalContext,
    evaluate_policy_catalog,
)
from apms.governance.proof_carrying_trade import (
    apply_governance_verdict_to_pct,
    verify_pct_integrity,
)
from apms.governance.schemas import (
    AuthorizationToken,
    ComplianceCheck,
    CounterfactualResult,
    GovernanceComplianceStatus,
    PolicyEvaluationRecord,
    ProofCarryingTrade,
    compute_audit_record_hash,
)

GENESIS_AUDIT_HASH = "0" * 64


@dataclass(frozen=True)
class ComplianceDecision:
    """Complete deterministic Governance verdict, PCT update, and optional AuthorizationToken."""

    pct: ProofCarryingTrade
    compliance_check: ComplianceCheck
    authorization_token: AuthorizationToken | None
    status: GovernanceComplianceStatus
    reason_codes: list[str]


def _resolve_status(
    *,
    digest_valid: bool,
    policy_results: Sequence[PolicyEvaluationRecord],
) -> GovernanceComplianceStatus:
    if not digest_valid:
        return "REJECTED"
    statuses = {r.status for r in policy_results}
    if "FAIL" in statuses:
        return "REJECTED"
    if "REQUIRES_REVISION" in statuses:
        return "REQUIRES_REVISION"
    if "DEFER" in statuses:
        return "DEFERRED"
    return "APPROVED"


class ComplianceEngine:
    """Zero-trust synchronous Compliance Gate gating execution behind POL-001..POL-012."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        authorization_engine: AuthorizationEngine | None = None,
    ) -> None:
        self._settings = settings
        self._auth_engine = authorization_engine
        self._client_repo = ClientRepository()
        self._market_repo = MarketRepository()
        self._portfolio_repo = PortfolioRepository()

    def _effective_settings(self) -> Settings:
        return get_settings() if self._settings is None else self._settings

    def _effective_auth_engine(self, cfg: Settings) -> AuthorizationEngine:
        if self._auth_engine is not None:
            return self._auth_engine
        return AuthorizationEngine(hmac_secret=cfg.apms_auth_hmac_secret.get_secret_value())

    def evaluate_and_authorize(
        self,
        session: Session,
        *,
        pct: ProofCarryingTrade,
        sim_session: int,
        simulation_run_id: str,
        sim_date: str,
        expires_in_sessions: int = 0,
        record_outbox_and_audit: bool = True,
    ) -> ComplianceDecision:
        """Verify PCT digest, recompute counterfactual from live DB, evaluate POL-001..012, and issue token."""
        cfg = self._effective_settings()
        auth_engine = self._effective_auth_engine(cfg)

        # 1. Zero-trust DB hydration (ignore caller assertions).
        portfolio_before = self._portfolio_repo.get_portfolio_state(session, pct.client_id)
        mandate = self._client_repo.get_active_mandate(session, pct.client_id, sim_session)
        instruments = self._market_repo.list_instruments(session)
        quotes = self._market_repo.get_quotes_for_session(session, sim_session)

        try:
            current_snapshot = self._market_repo.get_snapshot(session, sim_session)
            snapshot_exists = True
            current_snapshot_id = current_snapshot.snapshot_id
        except KeyError:
            snapshot_exists = False
            current_snapshot_id = pct.market_snapshot_id

        # 2. Verify cryptographic PCT integrity (ignores spoofed compliance_status/token on input).
        integrity = verify_pct_integrity(pct)
        digest_valid = integrity.valid

        # 3. Independently recompute CounterfactualResult directly against committed DB holdings & quotes.
        target_inst = instruments.get(pct.instrument_id)
        target_quote = quotes.get(pct.instrument_id)
        if target_inst is not None and target_quote is not None:
            recomputed_cf = CounterfactualEvaluator.evaluate(
                portfolio=portfolio_before,
                action=pct.action,
                instrument_id=pct.instrument_id,
                quantity=pct.quantity,
                instruments=instruments,
                quotes=quotes,
                market_snapshot_id=current_snapshot_id,
                rate_shock_bps=cfg.stress_rate_shock_bps,
                spread_shock_bps=cfg.stress_spread_shock_bps,
            )
        else:
            # Synthesize static counterfactual safely so missing-instrument/quote fails cleanly at POL-008/011.
            metrics = PortfolioValuator.valuate_single(portfolio_before, instruments, quotes)
            recomputed_cf = CounterfactualResult(
                client_id=portfolio_before.client_id,
                portfolio_version=portfolio_before.portfolio_version,
                market_snapshot_id=current_snapshot_id,
                pre_nav=metrics.nav,
                post_nav=metrics.nav,
                pre_cash=metrics.cash_balance,
                post_cash=metrics.cash_balance,
                estimated_fee_and_slippage=0.0,
                pre_liquidity_ratio=metrics.liquidity_ratio,
                post_liquidity_ratio=metrics.liquidity_ratio,
                pre_duration=metrics.duration,
                post_duration=metrics.duration,
                pre_hhi=metrics.hhi,
                post_hhi=metrics.hhi,
                pre_drawdown=metrics.rolling_drawdown,
                post_stressed_drawdown=metrics.rolling_drawdown,
                pre_issuer_weights=metrics.issuer_weights,
                pre_sector_weights=metrics.sector_weights,
                post_asset_class_weights=metrics.asset_class_weights,
                post_issuer_weights=metrics.issuer_weights,
                post_sector_weights=metrics.sector_weights,
                stress_drawdown_100bps_rate=0.0,
                stress_drawdown_150bps_spread=0.0,
            )

        # 4. Evaluate deterministic policy catalog (POL-001 through POL-012).
        ctx = PolicyEvalContext(
            mandate=mandate,
            portfolio_before=portfolio_before,
            counterfactual=recomputed_cf,
            action=pct.action,
            quantity=pct.quantity,
            instrument=target_inst,
            quote=target_quote,
            instruments_by_id=instruments,
            quotes_by_id=quotes,
            pct=pct,
            active_db_mandate_version=mandate.mandate_version,
            active_db_portfolio_version=portfolio_before.portfolio_version,
            current_snapshot_id=current_snapshot_id,
            snapshot_exists=snapshot_exists,
            max_execution_staleness_sessions=cfg.max_execution_staleness_sessions,
            drawdown_warning_ratio=cfg.drawdown_warning_ratio,
            policy_version=cfg.policy_version,
        )
        policy_results = evaluate_policy_catalog(ctx)

        verdict_status = _resolve_status(digest_valid=digest_valid, policy_results=policy_results)
        reason_codes: list[str] = list(integrity.reason_codes)
        for rec in policy_results:
            if rec.status != "PASS" and rec.reason_code is not None and rec.reason_code not in reason_codes:
                reason_codes.append(rec.reason_code)

        # 5. Persist ProofCarryingTradeRow & issue single-use AuthorizationToken ONLY on APPROVED.
        verdict_pct = apply_governance_verdict_to_pct(
            pct,
            compliance_status=verdict_status,
            policy_check_results=policy_results,
            authorization_token=None,
        )
        existing_pct = session.scalar(select(ProofCarryingTradeRow).where(ProofCarryingTradeRow.pct_id == pct.pct_id))
        if existing_pct is None:
            session.add(
                ProofCarryingTradeRow(
                    pct_id=verdict_pct.pct_id,
                    trade_id=verdict_pct.trade_id,
                    idempotency_key=verdict_pct.idempotency_key,
                    client_id=verdict_pct.client_id,
                    mandate_version=verdict_pct.mandate_version,
                    portfolio_version=verdict_pct.portfolio_version,
                    market_snapshot_id=verdict_pct.market_snapshot_id,
                    policy_version=verdict_pct.policy_version,
                    deliberation_id=verdict_pct.deliberation_id,
                    suitability_verification_mode=verdict_pct.suitability_verification_mode,
                    suitability_report_id=verdict_pct.suitability_report_id,
                    payload_sha256=verdict_pct.payload_sha256,
                    compliance_status=verdict_status,
                    payload=verdict_pct.model_dump(mode="json"),
                )
            )
        else:
            existing_pct.compliance_status = verdict_status
            existing_pct.payload = verdict_pct.model_dump(mode="json")
        session.flush()

        issued_token: AuthorizationToken | None = None
        if verdict_status == "APPROVED":
            issued_token = auth_engine.issue_token(
                session,
                pct=verdict_pct,
                expires_at_session=sim_session + expires_in_sessions,
            )
            verdict_pct = apply_governance_verdict_to_pct(
                verdict_pct,
                compliance_status="APPROVED",
                policy_check_results=policy_results,
                authorization_token=issued_token.hmac_signature,
            )
            row_for_update = session.scalar(
                select(ProofCarryingTradeRow).where(ProofCarryingTradeRow.pct_id == pct.pct_id)
            )
            if row_for_update is not None:
                row_for_update.payload = verdict_pct.model_dump(mode="json")

        check_id = uuid4()
        checked_utc = utc_now()
        check = ComplianceCheck(
            check_id=check_id,
            pct_id=verdict_pct.pct_id,
            trade_id=verdict_pct.trade_id,
            client_id=verdict_pct.client_id,
            policy_version=cfg.policy_version,
            compliance_status=verdict_status,
            digest_valid=digest_valid,
            policy_check_results=policy_results,
            reason_codes=reason_codes,
            recomputed_counterfactual=recomputed_cf,
            checked_utc=checked_utc,
        )
        session.add(
            ComplianceCheckRow(
                check_id=check_id,
                pct_id=verdict_pct.pct_id,
                trade_id=verdict_pct.trade_id,
                client_id=verdict_pct.client_id,
                policy_version=cfg.policy_version,
                compliance_status=verdict_status,
                digest_valid=digest_valid,
                policy_check_results=[r.model_dump(mode="json") for r in policy_results],
                reason_codes=reason_codes,
                checked_utc=checked_utc,
            )
        )

        if record_outbox_and_audit:
            self._append_decision_outbox_and_audit(
                session=session,
                simulation_run_id=simulation_run_id,
                sim_session=sim_session,
                sim_date=sim_date,
                verdict_pct=verdict_pct,
                status=verdict_status,
                reason_codes=reason_codes,
                token=issued_token,
            )

        session.flush()
        return ComplianceDecision(
            pct=verdict_pct,
            compliance_check=check,
            authorization_token=issued_token,
            status=verdict_status,
            reason_codes=reason_codes,
        )

    @staticmethod
    def _append_decision_outbox_and_audit(
        *,
        session: Session,
        simulation_run_id: str,
        sim_session: int,
        sim_date: str,
        verdict_pct: ProofCarryingTrade,
        status: GovernanceComplianceStatus,
        reason_codes: list[str],
        token: AuthorizationToken | None,
    ) -> None:
        event_type_map: dict[GovernanceComplianceStatus, str] = {
            "APPROVED": "TRADE_AUTHORIZED",
            "REJECTED": "TRADE_REJECTED",
            "DEFERRED": "TRADE_DEFERRED",
            "REQUIRES_REVISION": "TRADE_REQUIRES_REVISION",
            "PENDING": "TRADE_PENDING",
        }
        ev_type = event_type_map[status]
        next_seq = (
            session.scalar(
                select(func.coalesce(func.max(OutboxEventRow.client_event_seq), 0)).where(
                    OutboxEventRow.simulation_run_id == simulation_run_id,
                    OutboxEventRow.client_id == verdict_pct.client_id,
                )
            )
            or 0
        ) + 1
        outbox_payload: dict[str, Any] = {
            "pct_id": str(verdict_pct.pct_id),
            "trade_id": str(verdict_pct.trade_id),
            "client_id": verdict_pct.client_id,
            "compliance_status": status,
            "reason_codes": reason_codes,
            "authorization_token_id": str(token.token_id) if token is not None else None,
        }
        session.add(
            OutboxEventRow(
                event_id=uuid4(),
                simulation_run_id=simulation_run_id,
                client_id=verdict_pct.client_id,
                client_event_seq=next_seq,
                causation_id=verdict_pct.trade_id,
                topic="trade.decisions",
                event_type=ev_type,
                payload=outbox_payload,
            )
        )

        last_audit = session.scalar(
            select(AuditLedgerRow)
            .where(AuditLedgerRow.simulation_run_id == simulation_run_id)
            .order_by(AuditLedgerRow.sequence_no.desc())
            .limit(1)
        )
        prev_hash = last_audit.record_hash if last_audit is not None else GENESIS_AUDIT_HASH
        audit_payload: dict[str, Any] = {
            "simulation_run_id": simulation_run_id,
            "sim_session": sim_session,
            "sim_date": sim_date,
            "client_id": verdict_pct.client_id,
            "actor": "compliance_engine",
            "event_type": ev_type,
            **outbox_payload,
        }
        rec_hash = compute_audit_record_hash(prev_hash, audit_payload)
        session.add(
            AuditLedgerRow(
                event_id=uuid4(),
                simulation_run_id=simulation_run_id,
                sim_session=sim_session,
                sim_date=sim_date,
                client_id=verdict_pct.client_id,
                actor="compliance_engine",
                event_type=ev_type,
                event_payload=audit_payload,
                prev_hash=prev_hash,
                record_hash=rec_hash,
            )
        )


__all__ = [
    "ComplianceDecision",
    "ComplianceEngine",
    "GENESIS_AUDIT_HASH",
]
