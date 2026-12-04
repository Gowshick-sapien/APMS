"""Unit tests for Deliverable D2.9 ReasoningProvider protocols and deterministic MVP backings."""

from __future__ import annotations

import ast
from pathlib import Path
from uuid import uuid4

from apms.llm import (
    DecisionExplainerProtocol,
    DeterministicRegimeNarrator,
    DeterministicRuleMandateParser,
    MandateExtractorProtocol,
    MarketNarrativeProviderProtocol,
    TemplateAuditExplainer,
    build_default_reasoning_providers,
)


def test_reasoning_providers_protocol_conformance_and_repeatability() -> None:
    bundle = build_default_reasoning_providers()
    assert isinstance(bundle.mandate_extractor, MandateExtractorProtocol)
    assert isinstance(bundle.market_narrator, MarketNarrativeProviderProtocol)
    assert isinstance(bundle.decision_explainer, DecisionExplainerProtocol)

    parser = DeterministicRuleMandateParser()
    raw_text = (
        "Conservative mandate: no equity exposure, minimum rating AA, max credit 25%, "
        "min liquidity 30%, max duration 3.5 years, max drawdown 8%, restrict INS-CORP-14."
    )
    parsed1 = parser.extract_mandate_candidates(raw_text, "CLT-001")
    parsed2 = parser.extract_mandate_candidates(raw_text, "CLT-001")
    assert parsed1 == parsed2
    assert parsed1["risk_profile"] == "CONSERVATIVE"
    assert parsed1["restricted_classes"] == ["EQUITY_ETF"]
    assert parsed1["max_equity_exposure"] == 0.0
    assert parsed1["max_credit_tier"] == 2
    assert parsed1["max_credit_exposure"] == 0.25
    assert parsed1["min_liquidity_ratio"] == 0.30
    assert parsed1["max_duration"] == 3.5
    assert parsed1["max_drawdown_tolerance"] == 0.08
    assert parsed1["restricted_instruments"] == ["INS-CORP-14"]

    narrator = DeterministicRegimeNarrator()
    indicators = {
        "regime": "CREDIT_LIQUIDITY_STRESS",
        "market_stress_index": 0.72,
        "credit_spread_bbb_bps": 245.0,
        "policy_rate_pct": 0.0725,
        "yield_10y_pct": 0.0810,
    }
    events = [{"event_id": "EVT-012", "event_type": "CREDIT_DOWNGRADE", "target_id": "INS-CORP-14", "severity": "HIGH"}]
    n1 = narrator.synthesize_assessment("MKT-215", indicators, events)
    n2 = narrator.synthesize_assessment("MKT-215", indicators, events)
    assert n1 == n2
    assert n1["evidence_ids"] == ["MKT-215", "EVT-012"]
    assert "MKT-215" in n1["commentary"]
    assert "EVT-012" in n1["commentary"]

    explainer = TemplateAuditExplainer()
    pct_dict = {
        "pct_id": str(uuid4()),
        "client_id": "CLT-001",
        "action": "SELL",
        "quantity": 50.0,
        "instrument_id": "INS-CORP-14",
        "market_snapshot_id": "MKT-215",
        "suitability_verification_mode": "ANALYST_LEVEL_2",
        "compliance_status": "APPROVED",
        "evidence_ids": ["MKT-215", "EVT-012"],
        "counterfactual": {"pre_nav": 5_000_000.0, "post_nav": 4_999_500.0, "pre_duration": 3.4, "post_duration": 2.9},
    }
    adj_dict = {
        "outcome": "ACCEPT_MODIFIED",
        "decision_rationale": "Exit downgraded issuer to preserve credit tier compliance.",
    }
    txt1 = explainer.explain_decision(pct_dict, adj_dict)
    txt2 = explainer.explain_decision(pct_dict, adj_dict)
    assert txt1 == txt2
    assert "CLT-001" in txt1
    assert "INS-CORP-14" in txt1
    assert "MKT-215" in txt1
    assert "EVT-012" in txt1
    assert "ANALYST_LEVEL_2" in txt1


def test_d2_9_llm_modules_have_no_network_or_generator_dependencies() -> None:
    forbidden_prefixes = (
        "apms.data.generator",
        "apms.simulation",
        "apms.governance.compliance",
        "apms.governance.authorization",
        "openai",
        "anthropic",
        "httpx",
        "requests",
        "urllib.request",
    )
    for rel_path in ("src/apms/llm/__init__.py", "src/apms/llm/interface.py", "src/apms/llm/deterministic.py"):
        tree = ast.parse(Path(rel_path).read_text(encoding="utf-8"))
        mods = [
            *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
            *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
        ]
        assert not any(m.startswith(forbidden_prefixes) for m in mods)
