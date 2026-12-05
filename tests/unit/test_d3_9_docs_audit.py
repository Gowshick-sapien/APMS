"""Repository hygiene tests for D3.9 documentation, word ceiling, relative paths, and zero emojis."""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

EMOJI_PATTERN = re.compile(
    "[\U0001f300-\U0001faff\U00002600-\U000027bf\U0001f000-\U0001f02f\U0001f0a0-\U0001f0ff]",
    flags=re.UNICODE,
)

ABSOLUTE_PATH_PATTERN = re.compile(r"(?:[A-Za-z]:\\|/Users/|/home/|file:///)")


def test_submission_md_word_count_and_required_sections() -> None:
    sub_path = REPO_ROOT / "SUBMISSION.md"
    assert sub_path.exists()
    content = sub_path.read_text(encoding="utf-8")

    whitespace_words = len(content.split())
    regex_words = len(re.findall(r"\b[\w\-.\/:]+\b", content))
    assert whitespace_words <= 800, f"SUBMISSION.md exceeded 800-word ceiling ({whitespace_words} words)."
    assert regex_words <= 800

    required_markers = (
        "Submission Header:",
        "Candidate Name:",
        "Institution & Roll Identifier:",
        "GitHub Repository Link:",
        "Target Commit Hash:",
        "## 1. Problem Definition",
        "## 2. Solution Approach with Use Case",
        "## 3. User Interface Design",
        "## 4. System Architecture & Technical Approach",
        "## 5. Invariants, Concurrency & Edge Conditions",
        "## 6. Empirical Benchmarks & Performance Metrics",
        "## 7. Trade-Off Analysis & Scalability Limits",
        "## 8. AI Assistance Audit Log",
    )
    for marker in required_markers:
        assert marker in content, f"Missing required SUBMISSION.md marker: {marker}"

    # Verify reported runtime and evaluation numbers match generated reports artifacts.
    runtime_rep = json.loads((REPO_ROOT / "reports" / "benchmark_runtime.json").read_text(encoding="utf-8"))
    bench_rep = json.loads((REPO_ROOT / "reports" / "benchmark_report.json").read_text(encoding="utf-8"))
    oracle_rep = json.loads((REPO_ROOT / "reports" / "scenario_oracle_report.json").read_text(encoding="utf-8"))
    assert str(runtime_rep["total_duration_sec"]) in content
    assert str(oracle_rep["passed_count"]) in content
    cfg_c = bench_rep["variants"]["CONFIG_C_APMS_PCAP"]
    assert f"{float(cfg_c['mpi_pct']):.2f}%" in content or str(cfg_c["mpi_pct"]) in content
    assert f"{float(cfg_c['prr_pct']):.2f}%" in content or str(cfg_c["prr_pct"]) in content


def test_documentation_uses_only_relative_paths_and_core_docs_exist() -> None:
    required_docs = (
        REPO_ROOT / "README.md",
        REPO_ROOT / "SUBMISSION.md",
        REPO_ROOT / "APMS_Solution_Specification.md",
        REPO_ROOT / "docs" / "README.md",
        REPO_ROOT / "docs" / "00_System_Architecture_Specification.md",
        REPO_ROOT / "docs" / "01_Architecture_Decision_Records.md",
        REPO_ROOT / "docs" / "02_API_And_Governance_Specification.md",
        REPO_ROOT / "docs" / "03_User_Guide_And_System_Capabilities.md",
        REPO_ROOT / "docs" / "04_UI_UX_Design_System.md",
        REPO_ROOT / "docs" / "05_Empirical_Evaluation_Dossier.md",
        REPO_ROOT / "docs" / "06_Operations_And_Verification_Runbook.md",
        REPO_ROOT / "dataset_specification" / "README.md",
    )
    for req in required_docs:
        assert req.exists(), f"Missing required documentation file: {req.relative_to(REPO_ROOT)}"

    doc_files = [
        *required_docs,
        *sorted((REPO_ROOT / "dataset_specification").glob("*.md")),
    ]
    seen: set[Path] = set()
    for doc in doc_files:
        if doc in seen:
            continue
        seen.add(doc)
        text = doc.read_text(encoding="utf-8")
        matches = ABSOLUTE_PATH_PATTERN.findall(text)
        assert not matches, f"Absolute path token(s) found in {doc.relative_to(REPO_ROOT)}: {matches}"
        links = re.findall(r"\[[^\]]+\]\(([^)#]+)\)", text)
        for rel_target in links:
            if rel_target.startswith(("http://", "https://")):
                continue
            resolved = (doc.parent / rel_target).resolve()
            assert resolved.exists(), f"Broken relative markdown link {rel_target!r} in {doc.relative_to(REPO_ROOT)}"


def test_repository_contains_zero_emojis() -> None:
    scan_dirs = [REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT / "docs", REPO_ROOT / "dataset_specification"]
    scan_exts = {".py", ".ts", ".tsx", ".css", ".html", ".md", ".yaml", ".yml", ".json"}
    files_to_check = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "SUBMISSION.md",
        REPO_ROOT / "APMS_Solution_Specification.md",
    ]
    for base in scan_dirs:
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            if "node_modules" in p.parts or "dist" in p.parts:
                continue
            if p.suffix.lower() in scan_exts:
                files_to_check.append(p)

    for file_path in files_to_check:
        text = file_path.read_text(encoding="utf-8")
        hits = EMOJI_PATTERN.findall(text)
        assert not hits, f"Emoji character(s) found in {file_path.relative_to(REPO_ROOT)}: {hits}"
