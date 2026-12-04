"""Simulation tests for Deliverable D1.2 (13 issuers, 36 instruments, Session-0 DCF pricing)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from apms.data.generator.config import DEFAULT_CONFIG_PATH, load_generator_config
from apms.data.generator.instruments import (
    DEFAULT_INSTRUMENTS_PATH,
    build_and_write_instruments,
    generate_instrument_catalog,
    to_domain_instruments,
)
from apms.data.schemas import InstrumentCatalogFile


def test_instrument_catalog_counts_and_issuers() -> None:
    spec, _ = load_generator_config(DEFAULT_CONFIG_PATH)
    catalog = generate_instrument_catalog(
        start_date=spec.start_date,
        horizon_sessions=spec.num_sessions,
        schema_version=spec.data_schema_version,
    )
    assert len(catalog.issuers) == 13
    assert len(catalog.instruments) == 36

    class_counts = Counter(inst.asset_class for inst in catalog.instruments)
    assert class_counts == {
        "CASH": 2,
        "MONEY_MARKET": 4,
        "GOV_BOND": 8,
        "CORP_BOND": 14,
        "BOND_ETF": 4,
        "EQUITY_ETF": 4,
    }

    by_id = {inst.instrument_id: inst for inst in catalog.instruments}
    domain_map = to_domain_instruments(catalog)
    assert len(domain_map) == 36

    # Verify spec anchors from dataset_specification/02_Universe_And_Client_Population_Spec.md.
    assert by_id["INS-CORP-01"].maturity_session == 360
    assert by_id["INS-CORP-04"].issuer_id == "ISS-FIN-B" and by_id["INS-CORP-04"].initial_credit_rating == "AA"
    assert by_id["INS-CORP-07"].issuer_id == "ISS-FIN-B" and by_id["INS-CORP-07"].initial_credit_rating == "A"
    assert by_id["INS-MM-01"].maturity_session == 120
    assert by_id["INS-GOV-01"].maturity_session == 240
    assert by_id["INS-CORP-14"].issuer_id == "ISS-INF-B" and by_id["INS-CORP-14"].initial_credit_rating == "BB"

    # Diversified funds and equity credit nullability.
    for inst in catalog.instruments:
        if inst.asset_class == "EQUITY_ETF":
            assert inst.initial_credit_rating is None
            assert inst.initial_credit_tier is None
            assert inst.is_diversified_fund is True
        elif inst.asset_class == "BOND_ETF":
            assert inst.is_diversified_fund is True
        else:
            assert inst.is_diversified_fund is False
            assert inst.initial_credit_tier is not None

        if inst.maturity_session is not None:
            assert all(1 <= s <= min(500, inst.maturity_session) for s in inst.coupon_sessions)
            if inst.maturity_session <= 500 and inst.coupon_frequency > 0:
                assert inst.coupon_sessions[-1] == inst.maturity_session


def test_serialized_instruments_v1_determinism_and_file_parity(tmp_path: Path) -> None:
    p1 = tmp_path / "inst_1.json"
    p2 = tmp_path / "inst_2.json"
    _, sha1 = build_and_write_instruments(DEFAULT_CONFIG_PATH, p1)
    _, sha2 = build_and_write_instruments(DEFAULT_CONFIG_PATH, p2)
    assert sha1 == sha2

    # Committed datasets/instruments/instruments_v1.json must match freshly generated content 1:1.
    assert DEFAULT_INSTRUMENTS_PATH.exists()
    loaded = InstrumentCatalogFile.model_validate(json.loads(DEFAULT_INSTRUMENTS_PATH.read_text(encoding="utf-8")))
    assert len(loaded.instruments) == 36
    assert loaded == InstrumentCatalogFile.model_validate(json.loads(p1.read_text(encoding="utf-8")))
