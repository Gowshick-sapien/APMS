"""Declarative compliance policy catalog (POL-001 through POL-012) for APMS.

Every policy rule is a pure, stateless deterministic evaluator shared across
Track 1 Day-0 portfolio validation (POL-001..POL-010) and Track 2 zero-trust
transaction compliance authorization (POL-001..POL-012).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from apms.financial.schemas import (
    ClientMandate,
    Instrument,
    InstrumentQuote,
    PortfolioState,
)
from apms.governance.schemas import (
    CounterfactualResult,
    PolicyEvaluationRecord,
    PolicyStatus,
    ProofCarryingTrade,
)

POLICY_VERSION = "1.0.0"
_EPS = 1e-6
_QTY_EPS = 1e-9

EvalAction = Literal["BUY", "SELL", "STATIC_PORTFOLIO"]


def is_issuer_cap_applicable(instrument: Instrument) -> bool:
    """Return True if instrument contributes to single-name corporate issuer concentration (POL-004).

    Diversified ETFs (`is_diversified_fund == True`), cash equivalents (`CASH`), and
    sovereign debt (`SOVEREIGN`) are exempt from single-name corporate issuer caps.
    """
    return not instrument.is_diversified_fund and instrument.asset_class != "CASH" and instrument.sector != "SOVEREIGN"


def is_sector_cap_applicable(instrument: Instrument) -> bool:
    """Return True if instrument contributes to single-industry corporate sector caps (POL-005)."""
    return instrument.sector not in {"CASH_EQUIVALENT", "SOVEREIGN", "DIVERSIFIED_ETF"}


def _is_lot_multiple(quantity: float, min_lot_size: float) -> bool:
    """Check whether quantity equals a positive integer multiple of min_lot_size."""
    if quantity + _QTY_EPS < min_lot_size:
        return False
    ratio = quantity / min_lot_size
    return abs(ratio - round(ratio)) <= 1e-5


@dataclass(frozen=True)
class PolicyDefinition:
    """Metadata descriptor linking a policy code to its pure deterministic evaluator."""

    policy_code: str
    policy_name: str
    day0_applicable: bool
    evaluator: Callable[[PolicyEvalContext], PolicyEvaluationRecord]


@dataclass(frozen=True)
class PolicyEvalContext:
    """Immutable evaluation context supplied to each POL-001..POL-012 evaluator."""

    mandate: ClientMandate
    portfolio_before: PortfolioState
    counterfactual: CounterfactualResult
    action: EvalAction = "BUY"
    quantity: float = 0.0
    instrument: Instrument | None = None
    quote: InstrumentQuote | None = None
    instruments_by_id: dict[str, Instrument] = field(default_factory=dict)
    quotes_by_id: dict[str, InstrumentQuote] = field(default_factory=dict)
    pct: ProofCarryingTrade | None = None
    active_db_mandate_version: int | None = None
    active_db_portfolio_version: int | None = None
    current_snapshot_id: str | None = None
    snapshot_exists: bool = True
    max_execution_staleness_sessions: int = 0
    drawdown_warning_ratio: float = 0.85
    policy_version: str = POLICY_VERSION


def _make_record(
    policy_code: str,
    policy_name: str,
    status: PolicyStatus,
    ctx: PolicyEvalContext,
    *,
    reason_code: str | None = None,
    measured_value: float | str | None = None,
    threshold_value: float | str | None = None,
    details: str = "",
) -> PolicyEvaluationRecord:
    return PolicyEvaluationRecord(
        policy_code=policy_code,
        policy_name=policy_name,
        policy_version=ctx.policy_version,
        status=status,
        reason_code=reason_code,
        measured_value=measured_value,
        threshold_value=threshold_value,
        details=details,
    )


def evaluate_pol_001(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-001: Restricted Asset, Class, and Sector Prohibition."""
    code, name = "POL-001", "Restricted Asset / Category Prohibition"

    def _check_inst(inst: Instrument) -> str | None:
        if inst.instrument_id in ctx.mandate.restricted_instruments:
            return "POL-001_RESTRICTED_INSTRUMENT"
        if inst.asset_class in ctx.mandate.restricted_classes:
            return "POL-001_RESTRICTED_ASSET_CLASS"
        if inst.sector in ctx.mandate.restricted_sectors:
            return "POL-001_RESTRICTED_SECTOR"
        return None

    if ctx.action == "STATIC_PORTFOLIO":
        for inst_id, qty in ctx.portfolio_before.holdings.items():
            if qty <= _QTY_EPS:
                continue
            inst = ctx.instruments_by_id.get(inst_id)
            if inst is None:
                return _make_record(
                    code,
                    name,
                    "FAIL",
                    ctx,
                    reason_code="POL-001_UNKNOWN_INSTRUMENT",
                    measured_value=inst_id,
                )
            breach = _check_inst(inst)
            if breach:
                return _make_record(code, name, "FAIL", ctx, reason_code=breach, measured_value=inst_id)
        return _make_record(code, name, "PASS", ctx)

    if ctx.instrument is None:
        return _make_record(code, name, "FAIL", ctx, reason_code="POL-001_UNKNOWN_INSTRUMENT")
    if ctx.action == "SELL":
        # Allow divesting restricted holdings rather than trapping an existing prohibited position.
        return _make_record(code, name, "PASS", ctx, details="Liquidation of existing holding permitted.")
    breach = _check_inst(ctx.instrument)
    if breach:
        return _make_record(code, name, "FAIL", ctx, reason_code=breach, measured_value=ctx.instrument.instrument_id)
    return _make_record(code, name, "PASS", ctx, measured_value=ctx.instrument.instrument_id)


def evaluate_pol_002(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-002: Minimum Credit Quality Floor for Debt/Credit Holdings and Purchases."""
    code, name = "POL-002", "Minimum Credit Quality Floor"

    def _effective_tier(inst: Instrument) -> int | None:
        q = ctx.quotes_by_id.get(inst.instrument_id) if ctx.quotes_by_id else None
        if ctx.quote is not None and ctx.instrument is not None and inst.instrument_id == ctx.instrument.instrument_id:
            q = ctx.quote
        return q.credit_tier if q is not None else inst.credit_tier

    if ctx.action == "STATIC_PORTFOLIO":
        for inst_id, qty in ctx.portfolio_before.holdings.items():
            if qty <= _QTY_EPS:
                continue
            inst = ctx.instruments_by_id.get(inst_id)
            if inst is None or inst.asset_class == "EQUITY_ETF":
                continue
            tier = _effective_tier(inst)
            if tier is None or tier > ctx.mandate.max_credit_tier:
                return _make_record(
                    code,
                    name,
                    "FAIL",
                    ctx,
                    reason_code="POL-002_CREDIT_FLOOR_BREACH",
                    measured_value=tier,
                    threshold_value=ctx.mandate.max_credit_tier,
                )
        return _make_record(code, name, "PASS", ctx, threshold_value=ctx.mandate.max_credit_tier)

    if ctx.instrument is None:
        return _make_record(code, name, "FAIL", ctx, reason_code="POL-002_CREDIT_FLOOR_BREACH")
    if ctx.action == "SELL" or ctx.instrument.asset_class == "EQUITY_ETF":
        return _make_record(code, name, "PASS", ctx, threshold_value=ctx.mandate.max_credit_tier)

    tier = _effective_tier(ctx.instrument)
    if tier is None or tier > ctx.mandate.max_credit_tier:
        return _make_record(
            code,
            name,
            "FAIL",
            ctx,
            reason_code="POL-002_CREDIT_FLOOR_BREACH",
            measured_value=tier,
            threshold_value=ctx.mandate.max_credit_tier,
        )
    return _make_record(code, name, "PASS", ctx, measured_value=tier, threshold_value=ctx.mandate.max_credit_tier)


def evaluate_pol_003(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-003: Post-Trade Asset-Class Ceilings (Equity and Corporate Credit)."""
    code, name = "POL-003", "Post-Trade Asset-Class Ceiling"
    post_eq = ctx.counterfactual.post_asset_class_weights.get("EQUITY_ETF", 0.0)
    post_cred = ctx.counterfactual.post_asset_class_weights.get("CORP_BOND", 0.0)

    reducing_eq = ctx.action == "SELL" and ctx.instrument is not None and ctx.instrument.asset_class == "EQUITY_ETF"
    if post_eq > ctx.mandate.max_equity_exposure + _EPS and not reducing_eq:
        return _make_record(
            code,
            name,
            "FAIL",
            ctx,
            reason_code="POL-003_EQUITY_CAP_EXCEEDED",
            measured_value=round(post_eq, 6),
            threshold_value=ctx.mandate.max_equity_exposure,
        )

    reducing_cred = ctx.action == "SELL" and ctx.instrument is not None and ctx.instrument.asset_class == "CORP_BOND"
    if post_cred > ctx.mandate.max_credit_exposure + _EPS and not reducing_cred:
        return _make_record(
            code,
            name,
            "FAIL",
            ctx,
            reason_code="POL-003_CREDIT_CAP_EXCEEDED",
            measured_value=round(post_cred, 6),
            threshold_value=ctx.mandate.max_credit_exposure,
        )
    return _make_record(code, name, "PASS", ctx)


def evaluate_pol_004(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-004: Single-Name Corporate Issuer Concentration Cap."""
    code, name = "POL-004", "Single-Issuer Concentration Cap"
    cap = ctx.mandate.max_issuer_exposure

    if ctx.action == "STATIC_PORTFOLIO":
        capped_issuers = {
            inst.issuer_id for inst_id, inst in ctx.instruments_by_id.items() if is_issuer_cap_applicable(inst)
        }
        for issuer_id, weight in ctx.counterfactual.post_issuer_weights.items():
            if issuer_id in capped_issuers and weight > cap + _EPS:
                return _make_record(
                    code,
                    name,
                    "FAIL",
                    ctx,
                    reason_code="POL-004_ISSUER_EXPOSURE_EXCEEDED",
                    measured_value=round(weight, 6),
                    threshold_value=cap,
                    details=f"Issuer {issuer_id} exceeds cap.",
                )
        return _make_record(code, name, "PASS", ctx, threshold_value=cap)

    if ctx.instrument is not None and is_issuer_cap_applicable(ctx.instrument):
        issuer_id = ctx.instrument.issuer_id
        pre_w = ctx.counterfactual.pre_issuer_weights.get(issuer_id, 0.0)
        post_w = ctx.counterfactual.post_issuer_weights.get(issuer_id, 0.0)
        if post_w > cap + _EPS and not (ctx.action == "SELL" and post_w <= pre_w + _EPS):
            return _make_record(
                code,
                name,
                "FAIL",
                ctx,
                reason_code="POL-004_ISSUER_EXPOSURE_EXCEEDED",
                measured_value=round(post_w, 6),
                threshold_value=cap,
                details=f"Issuer {issuer_id} post-trade weight {post_w:.4f} > {cap:.4f}.",
            )
    return _make_record(code, name, "PASS", ctx, threshold_value=cap)


def evaluate_pol_005(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-005: Corporate Sector Concentration Cap."""
    code, name = "POL-005", "Sector Concentration Cap"
    cap = ctx.mandate.max_sector_exposure

    if ctx.action == "STATIC_PORTFOLIO":
        for sector, weight in ctx.counterfactual.post_sector_weights.items():
            if sector not in {"CASH_EQUIVALENT", "SOVEREIGN", "DIVERSIFIED_ETF"} and weight > cap + _EPS:
                return _make_record(
                    code,
                    name,
                    "FAIL",
                    ctx,
                    reason_code="POL-005_SECTOR_EXPOSURE_EXCEEDED",
                    measured_value=round(weight, 6),
                    threshold_value=cap,
                    details=f"Sector {sector} exceeds cap.",
                )
        return _make_record(code, name, "PASS", ctx, threshold_value=cap)

    if ctx.instrument is not None and is_sector_cap_applicable(ctx.instrument):
        sector = ctx.instrument.sector
        pre_w = ctx.counterfactual.pre_sector_weights.get(sector, 0.0)
        post_w = ctx.counterfactual.post_sector_weights.get(sector, 0.0)
        if post_w > cap + _EPS and not (ctx.action == "SELL" and post_w <= pre_w + _EPS):
            return _make_record(
                code,
                name,
                "FAIL",
                ctx,
                reason_code="POL-005_SECTOR_EXPOSURE_EXCEEDED",
                measured_value=round(post_w, 6),
                threshold_value=cap,
                details=f"Sector {sector} post-trade weight {post_w:.4f} > {cap:.4f}.",
            )
    return _make_record(code, name, "PASS", ctx, threshold_value=cap)


def evaluate_pol_006(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-006: Dynamic Liquidity-Adjusted Reserve Floor."""
    code, name = "POL-006", "Dynamic Liquidity-Adjusted Reserve"
    floor = ctx.mandate.min_liquidity_ratio
    pre_liq = ctx.counterfactual.pre_liquidity_ratio
    post_liq = ctx.counterfactual.post_liquidity_ratio

    if post_liq + _EPS < floor:
        if ctx.action == "SELL" and post_liq >= pre_liq - _EPS:
            return _make_record(
                code,
                name,
                "PASS",
                ctx,
                measured_value=round(post_liq, 6),
                threshold_value=floor,
                details="SELL improves or preserves liquidity reserve toward floor.",
            )
        return _make_record(
            code,
            name,
            "FAIL",
            ctx,
            reason_code="POL-006_LIQUIDITY_BELOW_MINIMUM",
            measured_value=round(post_liq, 6),
            threshold_value=floor,
        )
    return _make_record(code, name, "PASS", ctx, measured_value=round(post_liq, 6), threshold_value=floor)


def evaluate_pol_007(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-007: Pre-Trade Cash and Position Sufficiency (No Shorting or Overdraft)."""
    code, name = "POL-007", "Cash & Position Sufficiency"

    if ctx.counterfactual.post_cash < -_EPS:
        return _make_record(
            code,
            name,
            "FAIL",
            ctx,
            reason_code="POL-007_INSUFFICIENT_CASH",
            measured_value=round(ctx.counterfactual.post_cash, 6),
            threshold_value=0.0,
        )

    if ctx.action == "STATIC_PORTFOLIO":
        if ctx.portfolio_before.cash_balance < -_EPS:
            return _make_record(
                code,
                name,
                "FAIL",
                ctx,
                reason_code="POL-007_INSUFFICIENT_CASH",
                measured_value=ctx.portfolio_before.cash_balance,
                threshold_value=0.0,
            )
        return _make_record(code, name, "PASS", ctx, measured_value=ctx.portfolio_before.cash_balance)

    if ctx.instrument is None:
        return _make_record(code, name, "FAIL", ctx, reason_code="POL-007_MISSING_INSTRUMENT")

    if ctx.action == "SELL":
        held = ctx.portfolio_before.holdings.get(ctx.instrument.instrument_id, 0.0)
        if held + _QTY_EPS < ctx.quantity:
            return _make_record(
                code,
                name,
                "FAIL",
                ctx,
                reason_code="POL-007_INSUFFICIENT_HOLDING",
                measured_value=held,
                threshold_value=ctx.quantity,
            )
    return _make_record(
        code,
        name,
        "PASS",
        ctx,
        measured_value=round(ctx.counterfactual.post_cash, 6),
        threshold_value=0.0,
    )


def evaluate_pol_008(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-008: Instrument Tradability, Non-Default State, and Lot-Step Compliance."""
    code, name = "POL-008", "Tradability & Lot Size Compliance"

    if ctx.action == "STATIC_PORTFOLIO":
        for inst_id, qty in ctx.portfolio_before.holdings.items():
            if qty <= _QTY_EPS:
                continue
            inst = ctx.instruments_by_id.get(inst_id)
            if inst is None or not _is_lot_multiple(qty, inst.min_lot_size):
                return _make_record(
                    code,
                    name,
                    "FAIL",
                    ctx,
                    reason_code="POL-008_INVALID_LOT_SIZE",
                    measured_value=qty,
                )
        return _make_record(code, name, "PASS", ctx)

    if ctx.instrument is None or ctx.quote is None:
        return _make_record(code, name, "FAIL", ctx, reason_code="POL-008_MISSING_QUOTE")
    if ctx.quote.defaulted or ctx.instrument.defaulted:
        return _make_record(
            code,
            name,
            "FAIL",
            ctx,
            reason_code="POL-008_NON_TRADABLE_DEFAULTED",
            measured_value=ctx.instrument.instrument_id,
        )
    if not ctx.quote.is_tradable or not ctx.instrument.is_tradable:
        return _make_record(
            code,
            name,
            "FAIL",
            ctx,
            reason_code="POL-008_INSTRUMENT_SUSPENDED",
            measured_value=ctx.instrument.instrument_id,
        )
    if not _is_lot_multiple(ctx.quantity, ctx.instrument.min_lot_size):
        return _make_record(
            code,
            name,
            "FAIL",
            ctx,
            reason_code="POL-008_INVALID_LOT_SIZE",
            measured_value=ctx.quantity,
            threshold_value=ctx.instrument.min_lot_size,
        )
    return _make_record(
        code,
        name,
        "PASS",
        ctx,
        measured_value=ctx.quantity,
        threshold_value=ctx.instrument.min_lot_size,
    )


def evaluate_pol_009(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-009: Portfolio Duration Bound and Investment-Horizon Maturity Compatibility."""
    code, name = "POL-009", "Horizon & Portfolio Duration Bound"
    max_dur = ctx.mandate.max_duration
    pre_dur = ctx.counterfactual.pre_duration
    post_dur = ctx.counterfactual.post_duration

    if post_dur > max_dur + _EPS and not (ctx.action == "SELL" and post_dur <= pre_dur + _EPS):
        mat_exceeded = (
            ctx.action == "BUY"
            and ctx.instrument is not None
            and ctx.instrument.maturity_months_remaining is not None
            and ctx.instrument.maturity_months_remaining > float(ctx.mandate.investment_horizon_months) + _EPS
        )
        return _make_record(
            code,
            name,
            "FAIL",
            ctx,
            reason_code="POL-009_DURATION_CAP_EXCEEDED",
            measured_value=round(post_dur, 6),
            threshold_value=max_dur,
            details="POL-009_HORIZON_DURATION_MISMATCH" if mat_exceeded else "",
        )

    if ctx.action == "BUY" and ctx.instrument is not None and ctx.instrument.maturity_months_remaining is not None:
        if ctx.instrument.maturity_months_remaining > float(ctx.mandate.investment_horizon_months) + _EPS:
            return _make_record(
                code,
                name,
                "FAIL",
                ctx,
                reason_code="POL-009_HORIZON_DURATION_MISMATCH",
                measured_value=ctx.instrument.maturity_months_remaining,
                threshold_value=float(ctx.mandate.investment_horizon_months),
            )
    return _make_record(code, name, "PASS", ctx, measured_value=round(post_dur, 6), threshold_value=max_dur)


def evaluate_pol_010(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-010: Risk Profile Eligibility, Stress Loss Bound, and Drawdown Defense Rule."""
    code, name = "POL-010", "Risk Tolerance, Drawdown Defense & Stress Loss Bound"

    # (a) Asset risk-profile eligibility on purchases / Day-0 holdings.
    if ctx.mandate.risk_profile == "CONSERVATIVE":
        if ctx.action == "BUY" and ctx.instrument is not None:
            if ctx.instrument.asset_class == "EQUITY_ETF" and ctx.instrument.equity_beta > 1.05:
                return _make_record(
                    code,
                    name,
                    "FAIL",
                    ctx,
                    reason_code="POL-010_RISK_PROFILE_INELIGIBLE",
                    measured_value=ctx.instrument.equity_beta,
                    threshold_value=1.05,
                )
            tier = ctx.quote.credit_tier if ctx.quote is not None else ctx.instrument.credit_tier
            if ctx.instrument.asset_class != "EQUITY_ETF" and tier is not None and tier >= 5:
                return _make_record(
                    code,
                    name,
                    "FAIL",
                    ctx,
                    reason_code="POL-010_RISK_PROFILE_INELIGIBLE",
                    measured_value=tier,
                    threshold_value=4,
                )

    # (b) Counterfactual 1-step adverse stress loss ceiling (+100 bps rate / +150 bps spread).
    worst_stress = max(
        ctx.counterfactual.stress_drawdown_100bps_rate,
        ctx.counterfactual.stress_drawdown_150bps_spread,
    )
    if worst_stress > ctx.mandate.max_stress_loss_tolerance + _EPS:
        de_risking_sell = (
            ctx.action == "SELL"
            and ctx.counterfactual.post_duration <= ctx.counterfactual.pre_duration + _EPS
            and ctx.counterfactual.post_liquidity_ratio >= ctx.counterfactual.pre_liquidity_ratio - _EPS
        )
        if not de_risking_sell:
            return _make_record(
                code,
                name,
                "FAIL",
                ctx,
                reason_code="POL-010_STRESS_LOSS_EXCEEDED",
                measured_value=round(worst_stress, 6),
                threshold_value=ctx.mandate.max_stress_loss_tolerance,
            )

    # (c) Explicit max_drawdown_tolerance DRAWDOWN_DEFENSE rule (F-12).
    pre_dd = ctx.counterfactual.pre_drawdown
    max_dd = ctx.mandate.max_drawdown_tolerance
    defense_trigger = ctx.drawdown_warning_ratio * max_dd

    if ctx.action == "STATIC_PORTFOLIO":
        if pre_dd > max_dd + _EPS:
            return _make_record(
                code,
                name,
                "FAIL",
                ctx,
                reason_code="POL-010_MAX_DRAWDOWN_BREACH",
                measured_value=round(pre_dd, 6),
                threshold_value=max_dd,
            )
        return _make_record(code, name, "PASS", ctx, measured_value=round(worst_stress, 6), threshold_value=max_dd)

    if pre_dd >= defense_trigger - _EPS:
        increases_duration = ctx.counterfactual.post_duration > ctx.counterfactual.pre_duration + _EPS
        lowers_liquidity = ctx.counterfactual.post_liquidity_ratio < ctx.counterfactual.pre_liquidity_ratio - _EPS
        increases_risky_asset = (
            ctx.action == "BUY" and ctx.instrument is not None and ctx.instrument.asset_class != "CASH"
        )
        if increases_duration or lowers_liquidity or increases_risky_asset:
            return _make_record(
                code,
                name,
                "FAIL",
                ctx,
                reason_code="POL-010_DRAWDOWN_DEFENSE_RISK_INCREASE_BLOCKED",
                measured_value=round(pre_dd, 6),
                threshold_value=round(defense_trigger, 6),
                details=(
                    "Portfolio in DRAWDOWN_DEFENSE mode; only de-risking or liquidity-preserving actions permitted."
                ),
            )
        return _make_record(
            code,
            name,
            "PASS",
            ctx,
            measured_value=round(pre_dd, 6),
            threshold_value=max_dd,
            details="Risk-reducing trade permitted under DRAWDOWN_DEFENSE mode.",
        )

    if ctx.counterfactual.post_stressed_drawdown > max_dd + _EPS:
        return _make_record(
            code,
            name,
            "FAIL",
            ctx,
            reason_code="POL-010_MAX_DRAWDOWN_BREACH",
            measured_value=round(ctx.counterfactual.post_stressed_drawdown, 6),
            threshold_value=max_dd,
        )
    return _make_record(code, name, "PASS", ctx, measured_value=round(worst_stress, 6), threshold_value=max_dd)


def evaluate_pol_011(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-011: Market Snapshot Freshness and Price Validity."""
    code, name = "POL-011", "Market Snapshot Freshness & Validity"
    if ctx.action == "STATIC_PORTFOLIO":
        if not ctx.snapshot_exists:
            return _make_record(code, name, "FAIL", ctx, reason_code="POL-011_INVALID_MARKET_SNAPSHOT")
        return _make_record(
            code,
            name,
            "PASS",
            ctx,
            measured_value=0,
            threshold_value=ctx.max_execution_staleness_sessions,
        )

    if not ctx.snapshot_exists or ctx.quote is None or ctx.quote.dirty_price <= 0.0:
        return _make_record(code, name, "FAIL", ctx, reason_code="POL-011_INVALID_MARKET_SNAPSHOT")
    if ctx.quote.is_stale or ctx.quote.quote_age_sessions > ctx.max_execution_staleness_sessions:
        return _make_record(
            code,
            name,
            "DEFER",
            ctx,
            reason_code="POL-011_STALE_MARKET_SNAPSHOT",
            measured_value=ctx.quote.quote_age_sessions,
            threshold_value=ctx.max_execution_staleness_sessions,
        )
    return _make_record(
        code,
        name,
        "PASS",
        ctx,
        measured_value=ctx.quote.quote_age_sessions,
        threshold_value=ctx.max_execution_staleness_sessions,
    )


def evaluate_pol_012(ctx: PolicyEvalContext) -> PolicyEvaluationRecord:
    """POL-012: Optimistic Version and Market Snapshot State Lock."""
    code, name = "POL-012", "Optimistic Version & State Lock"
    if ctx.action == "STATIC_PORTFOLIO" or ctx.pct is None:
        return _make_record(code, name, "PASS", ctx)

    if ctx.active_db_mandate_version is not None and ctx.active_db_mandate_version != ctx.pct.mandate_version:
        return _make_record(
            code,
            name,
            "REQUIRES_REVISION",
            ctx,
            reason_code="POL-012_MANDATE_VERSION_MISMATCH",
            measured_value=ctx.pct.mandate_version,
            threshold_value=ctx.active_db_mandate_version,
        )
    if ctx.active_db_portfolio_version is not None and ctx.active_db_portfolio_version != ctx.pct.portfolio_version:
        return _make_record(
            code,
            name,
            "REQUIRES_REVISION",
            ctx,
            reason_code="POL-012_PORTFOLIO_VERSION_MISMATCH",
            measured_value=ctx.pct.portfolio_version,
            threshold_value=ctx.active_db_portfolio_version,
        )
    if ctx.current_snapshot_id is not None and ctx.current_snapshot_id != ctx.pct.market_snapshot_id:
        return _make_record(
            code,
            name,
            "REQUIRES_REVISION",
            ctx,
            reason_code="POL-012_SNAPSHOT_MISMATCH",
            measured_value=ctx.pct.market_snapshot_id,
            threshold_value=ctx.current_snapshot_id,
        )
    return _make_record(code, name, "PASS", ctx)


POLICY_CATALOG: tuple[PolicyDefinition, ...] = (
    PolicyDefinition("POL-001", "Restricted Asset / Category Prohibition", True, evaluate_pol_001),
    PolicyDefinition("POL-002", "Minimum Credit Quality Floor", True, evaluate_pol_002),
    PolicyDefinition("POL-003", "Post-Trade Asset-Class Ceiling", True, evaluate_pol_003),
    PolicyDefinition("POL-004", "Single-Issuer Concentration Cap", True, evaluate_pol_004),
    PolicyDefinition("POL-005", "Sector Concentration Cap", True, evaluate_pol_005),
    PolicyDefinition("POL-006", "Dynamic Liquidity-Adjusted Reserve", True, evaluate_pol_006),
    PolicyDefinition("POL-007", "Cash & Position Sufficiency", True, evaluate_pol_007),
    PolicyDefinition("POL-008", "Tradability & Lot Size Compliance", True, evaluate_pol_008),
    PolicyDefinition("POL-009", "Horizon & Portfolio Duration Bound", True, evaluate_pol_009),
    PolicyDefinition("POL-010", "Risk Tolerance, Drawdown Defense & Stress Loss Bound", True, evaluate_pol_010),
    PolicyDefinition("POL-011", "Market Snapshot Freshness & Validity", False, evaluate_pol_011),
    PolicyDefinition("POL-012", "Optimistic Version & State Lock", False, evaluate_pol_012),
)

POLICY_REGISTRY: dict[str, PolicyDefinition] = {p.policy_code: p for p in POLICY_CATALOG}


def evaluate_policy_catalog(ctx: PolicyEvalContext) -> list[PolicyEvaluationRecord]:
    """Evaluate all 12 policies (POL-001..POL-012) deterministically in catalog order."""
    return [policy.evaluator(ctx) for policy in POLICY_CATALOG]


def evaluate_day0_policies(ctx: PolicyEvalContext) -> list[PolicyEvaluationRecord]:
    """Evaluate the Day-0 static compliance subset (POL-001..POL-010)."""
    return [policy.evaluator(ctx) for policy in POLICY_CATALOG if policy.day0_applicable]
