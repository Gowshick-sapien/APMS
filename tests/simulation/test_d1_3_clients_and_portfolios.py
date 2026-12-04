"""Simulation tests for Deliverable D1.3 (50 clients, 52 mandates, LP feasibility, Day-0 portfolios)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import numpy as np

from apms.data.generator.clients import (
    DEFAULT_CLIENTS_PATH,
    build_and_write_clients,
    validate_all_mandates_lp_feasible,
)
from apms.data.generator.config import DEFAULT_CONFIG_PATH
from apms.data.generator.instruments import DEFAULT_INSTRUMENTS_PATH, to_domain_instruments
from apms.data.generator.portfolios import (
    DEFAULT_PORTFOLIOS_PATH,
    build_and_write_initial_portfolios,
)
from apms.data.schemas import ClientsFile, InitialPortfoliosFile, InstrumentCatalogFile
from apms.financial.schemas import OPERATING_CASH_INSTRUMENT_ID


def test_50_clients_52_mandates_lp_feasible_and_diverse() -> None:
    catalog = InstrumentCatalogFile.model_validate(json.loads(DEFAULT_INSTRUMENTS_PATH.read_text(encoding="utf-8")))
    instruments = list(to_domain_instruments(catalog).values())
    clients_file = ClientsFile.model_validate(json.loads(DEFAULT_CLIENTS_PATH.read_text(encoding="utf-8")))

    assert len(clients_file.clients) == 50
    assert len(clients_file.mandates) == 52

    seg_counts = Counter(c.segment for c in clients_file.clients)
    assert seg_counts == {
        "CAPITAL_PRESERVATION": 12,
        "INCOME_GENERATION": 10,
        "BALANCED_GROWTH": 12,
        "LONG_TERM_GROWTH": 10,
        "LIQUIDITY_FOCUSED": 6,
    }

    # VAL-CRD-04: All 52 mandates strictly LP-feasible.
    assert validate_all_mandates_lp_feasible(clients_file, instruments) is True

    # Verify v2 transitions.
    v2 = {m.client_id: m for m in clients_file.mandates if m.mandate_version == 2}
    assert set(v2.keys()) == {"CLT-015", "CLT-025"}
    assert v2["CLT-025"].effective_from_session == 180 and v2["CLT-025"].max_equity_exposure == 0.30
    assert v2["CLT-015"].effective_from_session == 300 and v2["CLT-015"].max_duration == 3.5

    # VAL-STA-05: Multi-level constraint diversity across 50 v1 mandates.
    v1 = [m for m in clients_file.mandates if m.mandate_version == 1]
    vecs = np.array(
        [
            [
                m.max_equity_exposure,
                m.max_credit_exposure,
                m.max_issuer_exposure,
                m.max_sector_exposure,
                m.min_liquidity_ratio,
                m.max_duration / 10.0,
                m.max_drawdown_tolerance,
                m.max_stress_loss_tolerance,
                float(m.investment_horizon_months) / 120.0,
            ]
            for m in v1
        ],
        dtype=np.float64,
    )
    # Pairwise normalized Euclidean distances > 0.02
    diffs = vecs[:, None, :] - vecs[None, :, :]
    dists = np.linalg.norm(diffs, axis=-1)
    np.fill_diagonal(dists, np.inf)
    assert float(dists.min()) > 0.02

    # Between-segment variance > within-segment variance.
    global_mean = vecs.mean(axis=0)
    between_var = 0.0
    within_var = 0.0
    segments = [m.segment for m in v1]
    for seg in set(segments):
        mask = np.array([s == seg for s in segments])
        seg_vecs = vecs[mask]
        seg_mean = seg_vecs.mean(axis=0)
        between_var += float(mask.sum()) * float(np.sum((seg_mean - global_mean) ** 2))
        within_var += float(np.sum((seg_vecs - seg_mean) ** 2))
    assert between_var > within_var


def test_day0_initial_portfolios_edge_cases_and_determinism(tmp_path: Path) -> None:
    c_file_a, c_sha_a = build_and_write_clients(DEFAULT_CONFIG_PATH, DEFAULT_INSTRUMENTS_PATH, tmp_path / "c1.json")
    c_file_b, c_sha_b = build_and_write_clients(DEFAULT_CONFIG_PATH, DEFAULT_INSTRUMENTS_PATH, tmp_path / "c2.json")
    assert c_sha_a == c_sha_b

    p_file_a, p_sha_a = build_and_write_initial_portfolios(
        DEFAULT_CONFIG_PATH, DEFAULT_INSTRUMENTS_PATH, tmp_path / "c1.json", tmp_path / "p1.json"
    )
    p_file_b, p_sha_b = build_and_write_initial_portfolios(
        DEFAULT_CONFIG_PATH, DEFAULT_INSTRUMENTS_PATH, tmp_path / "c2.json", tmp_path / "p2.json"
    )
    assert p_sha_a == p_sha_b

    portfolios = InitialPortfoliosFile.model_validate(json.loads(DEFAULT_PORTFOLIOS_PATH.read_text(encoding="utf-8")))
    assert len(portfolios.portfolios) == 50

    by_id = {p.client_id: p for p in portfolios.portfolios}
    for p in portfolios.portfolios:
        assert p.day0_compliance_status == "PASS"
        assert all(h.instrument_id != OPERATING_CASH_INSTRUMENT_ID for h in p.holdings)

    # Mandatory Day-0 edge holdings for EVT-010 and EVT-015.
    assert any(h.instrument_id == "INS-CORP-08" for h in by_id["CLT-014"].holdings)
    assert any(h.instrument_id == "INS-CORP-08" for h in by_id["CLT-024"].holdings)
    assert any(h.instrument_id == "INS-CORP-14" for h in by_id["CLT-038"].holdings)
    assert any(h.instrument_id == "INS-CORP-14" for h in by_id["CLT-041"].holdings)
