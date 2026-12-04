"""Deterministic 50-client profile and 52-mandate generator with LP feasibility verification (D1.3)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
from scipy.optimize import linprog  # type: ignore[import-untyped]

from apms.data.generator.config import (
    DEFAULT_CONFIG_PATH,
    SeedOrchestrator,
    compute_normalized_file_sha256,
    load_generator_config,
)
from apms.data.generator.instruments import (
    DEFAULT_INSTRUMENTS_PATH,
    build_and_write_instruments,
    to_domain_instruments,
)
from apms.data.schemas import ClientsFile, InstrumentCatalogFile
from apms.financial.schemas import (
    OPERATING_CASH_INSTRUMENT_ID,
    AssetClass,
    ClientMandate,
    ClientProfile,
    ClientSegment,
    Instrument,
    PrimaryObjective,
    RiskProfile,
    Sector,
)
from apms.governance.policies import is_issuer_cap_applicable, is_sector_cap_applicable

DEFAULT_CLIENTS_PATH = Path("datasets/clients/clients_v1.json")


@dataclass(frozen=True)
class _SegmentBounds:
    segment: ClientSegment
    count: int
    primary_objective: PrimaryObjective
    risk_profiles: tuple[RiskProfile, ...]
    capital_range: tuple[float, float]
    eq_target_range: tuple[float, float]
    eq_cap_range: tuple[float, float]
    cred_cap_range: tuple[float, float]
    min_liq_range: tuple[float, float]
    credit_tiers: tuple[int, ...]
    horizon_range: tuple[int, int]
    max_dur_range: tuple[float, float]
    max_iss_range: tuple[float, float]
    max_sec_range: tuple[float, float]
    max_dd_range: tuple[float, float]
    max_stress_range: tuple[float, float]


_SEGMENT_SPECS: tuple[_SegmentBounds, ...] = (
    _SegmentBounds(
        segment="CAPITAL_PRESERVATION",
        count=12,
        primary_objective="PRESERVATION",
        risk_profiles=("CONSERVATIVE",),
        capital_range=(5_000_000.0, 25_000_000.0),
        eq_target_range=(0.00, 0.10),
        eq_cap_range=(0.05, 0.15),
        cred_cap_range=(0.15, 0.30),
        min_liq_range=(0.15, 0.30),
        credit_tiers=(2, 3),
        horizon_range=(12, 36),
        max_dur_range=(2.0, 3.5),
        max_iss_range=(0.06, 0.08),
        max_sec_range=(0.18, 0.25),
        max_dd_range=(0.06, 0.12),
        max_stress_range=(0.03, 0.06),
    ),
    _SegmentBounds(
        segment="INCOME_GENERATION",
        count=10,
        primary_objective="INCOME",
        risk_profiles=("CONSERVATIVE", "MODERATE"),
        capital_range=(3_000_000.0, 20_000_000.0),
        eq_target_range=(0.05, 0.18),
        eq_cap_range=(0.10, 0.25),
        cred_cap_range=(0.35, 0.55),
        min_liq_range=(0.10, 0.20),
        credit_tiers=(3, 4),
        horizon_range=(36, 60),
        max_dur_range=(3.5, 5.5),
        max_iss_range=(0.08, 0.10),
        max_sec_range=(0.22, 0.30),
        max_dd_range=(0.10, 0.16),
        max_stress_range=(0.05, 0.09),
    ),
    _SegmentBounds(
        segment="BALANCED_GROWTH",
        count=12,
        primary_objective="BALANCED",
        risk_profiles=("MODERATE",),
        capital_range=(2_000_000.0, 30_000_000.0),
        eq_target_range=(0.25, 0.38),
        eq_cap_range=(0.30, 0.45),
        cred_cap_range=(0.25, 0.45),
        min_liq_range=(0.08, 0.15),
        credit_tiers=(4,),
        horizon_range=(48, 84),
        max_dur_range=(4.0, 6.0),
        max_iss_range=(0.10, 0.12),
        max_sec_range=(0.25, 0.35),
        max_dd_range=(0.14, 0.22),
        max_stress_range=(0.07, 0.12),
    ),
    _SegmentBounds(
        segment="LONG_TERM_GROWTH",
        count=10,
        primary_objective="GROWTH",
        risk_profiles=("AGGRESSIVE",),
        capital_range=(1_000_000.0, 15_000_000.0),
        eq_target_range=(0.45, 0.58),
        eq_cap_range=(0.55, 0.70),
        cred_cap_range=(0.20, 0.40),
        min_liq_range=(0.05, 0.10),
        credit_tiers=(4, 5),
        horizon_range=(84, 120),
        max_dur_range=(5.0, 8.5),
        max_iss_range=(0.12, 0.16),
        max_sec_range=(0.30, 0.40),
        max_dd_range=(0.20, 0.32),
        max_stress_range=(0.10, 0.18),
    ),
    _SegmentBounds(
        segment="LIQUIDITY_FOCUSED",
        count=6,
        primary_objective="LIQUIDITY",
        risk_profiles=("CONSERVATIVE",),
        capital_range=(5_000_000.0, 50_000_000.0),
        eq_target_range=(0.00, 0.05),
        eq_cap_range=(0.00, 0.10),
        cred_cap_range=(0.05, 0.20),
        min_liq_range=(0.35, 0.60),
        credit_tiers=(2,),
        horizon_range=(6, 24),
        max_dur_range=(1.0, 2.2),
        max_iss_range=(0.06, 0.08),
        max_sec_range=(0.15, 0.20),
        max_dd_range=(0.05, 0.09),
        max_stress_range=(0.02, 0.05),
    ),
)


def _instrument_stress_loss(inst: Instrument) -> float:
    """Compute conservative 1-step +100 bps rate / +150 bps spread loss proxy per unit weight."""
    rate_loss = inst.modified_duration * 0.01
    spread_loss = inst.modified_duration * 0.015 if inst.asset_class == "CORP_BOND" else 0.0
    eq_loss = 0.04 * inst.equity_beta if inst.asset_class == "EQUITY_ETF" else 0.0
    return max(rate_loss, spread_loss, eq_loss)


def solve_mandate_lp_feasibility(
    mandate: ClientMandate,
    instruments: list[Instrument],
) -> npt.NDArray[np.float64] | None:
    """Solve explicit LP over the 36-instrument polytope; return feasible weights or None."""
    n = len(instruments)
    bounds: list[tuple[float, float]] = []
    for inst in instruments:
        eligible = True
        if inst.instrument_id in mandate.restricted_instruments:
            eligible = False
        if inst.asset_class in mandate.restricted_classes:
            eligible = False
        if inst.sector in mandate.restricted_sectors:
            eligible = False
        if inst.asset_class != "EQUITY_ETF":
            if inst.credit_tier is None or inst.credit_tier > mandate.max_credit_tier:
                eligible = False
        if mandate.risk_profile == "CONSERVATIVE":
            if inst.asset_class == "EQUITY_ETF" and inst.equity_beta > 1.05:
                eligible = False
            if inst.asset_class != "EQUITY_ETF" and inst.credit_tier is not None and inst.credit_tier >= 5:
                eligible = False
        bounds.append((0.0, 1.0 if eligible else 0.0))

    a_ub: list[list[float]] = []
    b_ub: list[float] = []

    # Equity and corporate credit ceilings (POL-003).
    a_ub.append([1.0 if i.asset_class == "EQUITY_ETF" else 0.0 for i in instruments])
    b_ub.append(mandate.max_equity_exposure)
    a_ub.append([1.0 if i.asset_class == "CORP_BOND" else 0.0 for i in instruments])
    b_ub.append(mandate.max_credit_exposure)

    # Single-name corporate issuer caps (POL-004).
    capped_issuers = sorted({i.issuer_id for i in instruments if is_issuer_cap_applicable(i)})
    for iss in capped_issuers:
        a_ub.append([1.0 if (i.issuer_id == iss and is_issuer_cap_applicable(i)) else 0.0 for i in instruments])
        b_ub.append(mandate.max_issuer_exposure)

    # Corporate sector caps (POL-005).
    capped_sectors = sorted({i.sector for i in instruments if is_sector_cap_applicable(i)})
    for sec in capped_sectors:
        a_ub.append([1.0 if i.sector == sec else 0.0 for i in instruments])
        b_ub.append(mandate.max_sector_exposure)

    # Dynamic liquidity reserve floor (POL-006): -sum(h_i * w_i) <= -min_liquidity_ratio.
    a_ub.append([-i.base_liquidity_haircut for i in instruments])
    b_ub.append(-mandate.min_liquidity_ratio)

    # Max duration (POL-009).
    a_ub.append([i.modified_duration for i in instruments])
    b_ub.append(mandate.max_duration)

    # 1-step stress loss tolerance (POL-010).
    a_ub.append([_instrument_stress_loss(i) for i in instruments])
    b_ub.append(mandate.max_stress_loss_tolerance)

    # Sum to 1.0 equality constraint.
    a_eq = [[1.0] * n]
    b_eq = [1.0]

    # Small deterministic objective favoring target-aligned liquidity & duration balance.
    c = np.array([0.01 * i.modified_duration for i in instruments], dtype=np.float64)
    res = linprog(c, A_ub=a_ub, b_ub=b_ub, A_eq=a_eq, b_eq=b_eq, bounds=bounds, method="highs")
    if not res.success:
        return None
    return np.asarray(res.x, dtype=np.float64)


def _sample_target_weights(
    rng: np.random.Generator,
    eq_w: float,
    cred_cap: float,
    min_liq: float,
    zero_equity: bool,
) -> dict[AssetClass, float]:
    if zero_equity:
        eq_w = 0.0
    cash_w = round(float(np.clip(min_liq * 0.45 + rng.uniform(0.02, 0.06), 0.03, 0.40)), 4)
    mm_w = round(float(np.clip(min_liq * 0.45 + rng.uniform(0.02, 0.06), 0.03, 0.35)), 4)
    cred_w = round(float(np.clip(cred_cap - rng.uniform(0.04, 0.12), 0.02, max(0.02, cred_cap - 0.03))), 4)
    betf_w = round(float(rng.uniform(0.05, 0.15)), 4)

    max_non_gov = max(0.05, 0.95 - eq_w)
    non_gov_sum = cash_w + mm_w + cred_w + betf_w
    if non_gov_sum > max_non_gov:
        scale = max_non_gov / non_gov_sum
        cash_w = round(cash_w * scale, 4)
        mm_w = round(mm_w * scale, 4)
        cred_w = round(cred_w * scale, 4)
        betf_w = round(betf_w * scale, 4)
    gov_w = round(1.0 - (cash_w + mm_w + cred_w + betf_w + eq_w), 6)
    return {
        "CASH": cash_w,
        "MONEY_MARKET": mm_w,
        "GOV_BOND": gov_w,
        "CORP_BOND": cred_w,
        "BOND_ETF": betf_w,
        "EQUITY_ETF": round(eq_w, 6),
    }


@dataclass
class _EdgeOverrides:
    restricted_instruments: list[str]
    restricted_classes: list[AssetClass]
    restricted_sectors: list[Sector]
    tags: list[str]
    zero_equity: bool = False
    min_liquidity_ratio: float | None = None
    max_credit_tier: int | None = None
    investment_horizon_months: int | None = None
    max_duration: float | None = None


def _apply_edge_overrides(client_id: str) -> _EdgeOverrides:
    """Return explicit edge-case overrides matching 02_Universe Section 2.2."""
    ov = _EdgeOverrides(
        restricted_instruments=[],
        restricted_classes=[],
        restricted_sectors=[],
        tags=[],
    )
    if client_id in {"CLT-001", "CLT-002", "CLT-045"}:
        ov.restricted_classes = ["EQUITY_ETF"]
        ov.zero_equity = True
        ov.tags = ["ZERO_EQUITY"]
    if client_id in {"CLT-005", "CLT-018"}:
        ov.restricted_sectors = ["ENERGY"] if client_id == "CLT-005" else ["INFRASTRUCTURE"]
        ov.tags = ["SECTOR_EXCLUSION"]
    if client_id in {"CLT-009", "CLT-029"}:
        ov.restricted_instruments = ["INS-CORP-10", "INS-CORP-14"]
        ov.tags = ["INSTRUMENT_BLACKLIST"]
    if client_id in {"CLT-014", "CLT-024"}:
        ov.max_credit_tier = 4
        ov.tags = ["FALLEN_ANGEL_EXPOSED"]
    if client_id in {"CLT-038", "CLT-041"}:
        ov.max_credit_tier = 5
        ov.tags = ["DEFAULT_EXPOSED"]
    if client_id in {"CLT-046", "CLT-049"}:
        ov.investment_horizon_months = 12 if client_id == "CLT-046" else 18
        ov.min_liquidity_ratio = 0.50
        ov.max_duration = 1.8 if client_id == "CLT-046" else 2.0
        ov.tags = ["COMPRESSED_HORIZON_HIGH_LIQ"]
    if client_id in {"CLT-015", "CLT-025"}:
        ov.tags = ["MID_RUN_MANDATE_V2"]
    return ov


def generate_clients_and_mandates(
    instruments: list[Instrument],
    *,
    root_seed: int = 20261203,
    schema_version: str = "1.0.0",
) -> ClientsFile:
    """Generate 50 individualized clients and 52 LP-feasible versioned mandates."""
    sub_seeds = load_generator_config(DEFAULT_CONFIG_PATH)[0].derived_sub_seeds
    orch = SeedOrchestrator(root_seed=root_seed, derived_sub_seeds=sub_seeds)
    rng = orch.rng("CLIENT")

    clients: list[ClientProfile] = []
    mandates: list[ClientMandate] = []
    idx = 1

    for seg in _SEGMENT_SPECS:
        for _ in range(seg.count):
            client_id = f"CLT-{idx:03d}"
            idx += 1
            ov = _apply_edge_overrides(client_id)

            # Retry sampling until LP feasibility passes strictly.
            for _attempt in range(200):
                capital = round(float(rng.uniform(*seg.capital_range)), -3)
                risk_prof: RiskProfile = seg.risk_profiles[int(rng.integers(0, len(seg.risk_profiles)))]
                zero_eq = ov.zero_equity
                eq_cap = 0.0 if zero_eq else round(float(rng.uniform(*seg.eq_cap_range)), 4)
                eq_target = (
                    0.0
                    if (zero_eq or eq_cap < 0.03)
                    else round(
                        float(
                            rng.uniform(
                                seg.eq_target_range[0],
                                max(seg.eq_target_range[0], min(seg.eq_target_range[1], eq_cap - 0.03)),
                            )
                        ),
                        4,
                    )
                )
                cred_cap = round(float(rng.uniform(*seg.cred_cap_range)), 4)
                min_liq = (
                    ov.min_liquidity_ratio
                    if ov.min_liquidity_ratio is not None
                    else round(float(rng.uniform(*seg.min_liq_range)), 4)
                )
                max_tier = (
                    ov.max_credit_tier
                    if ov.max_credit_tier is not None
                    else seg.credit_tiers[int(rng.integers(0, len(seg.credit_tiers)))]
                )
                horizon = (
                    ov.investment_horizon_months
                    if ov.investment_horizon_months is not None
                    else int(rng.integers(seg.horizon_range[0], seg.horizon_range[1] + 1))
                )
                max_dur = (
                    ov.max_duration if ov.max_duration is not None else round(float(rng.uniform(*seg.max_dur_range)), 2)
                )
                max_iss = round(float(rng.uniform(*seg.max_iss_range)), 4)
                max_sec = round(float(rng.uniform(*seg.max_sec_range)), 4)
                max_dd = round(float(rng.uniform(*seg.max_dd_range)), 4)
                max_stress = round(float(rng.uniform(*seg.max_stress_range)), 4)
                drift_tol = round(float(rng.uniform(0.03, 0.07)), 4)
                lam = round(float(rng.uniform(1.5, 9.0)), 2)

                target_weights = _sample_target_weights(rng, eq_target, cred_cap, min_liq, zero_eq)

                # Ensure CLT-025 starts with max_equity_exposure >= 0.40 before v2 tightens to 0.30.
                if client_id == "CLT-025":
                    eq_cap = 0.42
                    target_weights["EQUITY_ETF"] = 0.35
                    target_weights["GOV_BOND"] = round(
                        1.0 - sum(v for k, v in target_weights.items() if k != "GOV_BOND"), 6
                    )

                mandate = ClientMandate(
                    client_id=client_id,
                    mandate_version=1,
                    effective_from_session=0,
                    segment=seg.segment,
                    risk_profile=risk_prof,
                    primary_objective=seg.primary_objective,
                    investment_horizon_months=horizon,
                    target_weights=target_weights,
                    drift_tolerance=drift_tol,
                    max_equity_exposure=eq_cap,
                    max_credit_exposure=cred_cap,
                    max_issuer_exposure=max_iss,
                    max_sector_exposure=max_sec,
                    min_liquidity_ratio=min_liq,
                    max_credit_tier=max_tier,
                    max_duration=max_dur,
                    max_drawdown_tolerance=max_dd,
                    max_stress_loss_tolerance=max_stress,
                    risk_aversion_lambda=lam,
                    rebalance_cadence_sessions=20,
                    restricted_instruments=list(ov.restricted_instruments),
                    restricted_classes=list(ov.restricted_classes),
                    restricted_sectors=list(ov.restricted_sectors),
                )
                if solve_mandate_lp_feasibility(mandate, instruments) is not None:
                    clients.append(
                        ClientProfile(
                            client_id=client_id,
                            client_label=f"{seg.segment.title().replace('_', ' ')} Account {idx - 1:02d}",
                            segment=seg.segment,
                            initial_capital=capital,
                            edge_profile_tags=list(ov.tags),
                        )
                    )
                    mandates.append(mandate)
                    break
            else:
                raise RuntimeError(f"Failed to sample LP-feasible mandate for {client_id}.")

    # Add 2 mid-run mandate_version = 2 transitions (EVT-004 CLT-025@180, EVT-009 CLT-015@300).
    m_by_id = {m.client_id: m for m in mandates}

    m25_v1 = m_by_id["CLT-025"]
    tw25_v2 = dict(m25_v1.target_weights)
    if tw25_v2["EQUITY_ETF"] > 0.27:
        delta = round(tw25_v2["EQUITY_ETF"] - 0.25, 6)
        tw25_v2["EQUITY_ETF"] = 0.25
        tw25_v2["GOV_BOND"] = round(tw25_v2["GOV_BOND"] + delta, 6)
    m25_v2 = m25_v1.model_copy(
        update={
            "mandate_version": 2,
            "effective_from_session": 180,
            "max_equity_exposure": 0.30,
            "target_weights": tw25_v2,
        }
    )
    assert solve_mandate_lp_feasibility(m25_v2, instruments) is not None
    mandates.append(m25_v2)

    m15_v1 = m_by_id["CLT-015"]
    m15_v2 = m15_v1.model_copy(
        update={
            "mandate_version": 2,
            "effective_from_session": 300,
            "max_duration": 3.5,
            "min_liquidity_ratio": 0.22,
        }
    )
    assert solve_mandate_lp_feasibility(m15_v2, instruments) is not None
    mandates.append(m15_v2)

    return ClientsFile(schema_version=schema_version, clients=clients, mandates=mandates)


def build_and_write_clients(
    config_path: Path = DEFAULT_CONFIG_PATH,
    instruments_path: Path = DEFAULT_INSTRUMENTS_PATH,
    output_path: Path = DEFAULT_CLIENTS_PATH,
) -> tuple[ClientsFile, str]:
    """Generate and persist clients_v1.json deterministically."""
    spec, _ = load_generator_config(config_path)
    if not instruments_path.exists():
        catalog, _ = build_and_write_instruments(config_path, instruments_path)
    else:
        catalog = InstrumentCatalogFile.model_validate(json.loads(instruments_path.read_text(encoding="utf-8")))
    instruments = list(to_domain_instruments(catalog).values())

    clients_file = generate_clients_and_mandates(
        instruments,
        root_seed=spec.root_seed,
        schema_version=spec.data_schema_version,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(clients_file.model_dump(mode="json"), indent=2) + "\n"
    output_path.write_bytes(serialized.encode("utf-8"))
    return clients_file, compute_normalized_file_sha256(output_path)


def validate_all_mandates_lp_feasible(
    clients_file: ClientsFile,
    instruments: list[Instrument],
) -> bool:
    """Verify VAL-CRD-04 across every mandate version (52/52)."""
    return all(solve_mandate_lp_feasibility(m, instruments) is not None for m in clients_file.mandates)


def is_operating_cash(instrument_id: str) -> bool:
    """Check whether instrument_id is the operating cash ledger."""
    return instrument_id == OPERATING_CASH_INSTRUMENT_ID
