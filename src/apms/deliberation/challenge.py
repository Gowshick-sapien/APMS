"""PCAP Stage 2 challenge deduplication and severity summary helpers (Deliverable D2.11)."""

from __future__ import annotations

from collections.abc import Sequence

from apms.deliberation.schemas import Challenge, ChallengeCategory, ChallengeSeverity

_SEVERITY_RANK: dict[ChallengeSeverity, int] = {
    "CRITICAL": 4,
    "HIGH": 3,
    "MODERATE": 2,
    "LOW": 1,
}


def challenge_dedup_key(challenge: Challenge) -> tuple[ChallengeCategory, tuple[str, ...]]:
    """Canonical deduplication key preventing repeated identical challenges."""
    return (challenge.category, tuple(sorted(challenge.affected_constraints)))


def deduplicate_challenges(challenges: Sequence[Challenge]) -> list[Challenge]:
    """Deduplicate challenges on (category, sorted affected_constraints), retaining max severity."""
    selected: dict[tuple[ChallengeCategory, tuple[str, ...]], Challenge] = {}
    ordered_keys: list[tuple[ChallengeCategory, tuple[str, ...]]] = []
    for ch in challenges:
        key = challenge_dedup_key(ch)
        if key not in selected:
            selected[key] = ch
            ordered_keys.append(key)
        elif _SEVERITY_RANK[ch.severity] > _SEVERITY_RANK[selected[key].severity]:
            selected[key] = ch
    return [selected[k] for k in ordered_keys]


def summarize_challenge_severities(challenges: Sequence[Challenge]) -> dict[ChallengeSeverity, int]:
    """Return challenge counts grouped by calibrated severity level."""
    counts: dict[ChallengeSeverity, int] = {"CRITICAL": 0, "HIGH": 0, "MODERATE": 0, "LOW": 0}
    for ch in challenges:
        counts[ch.severity] += 1
    return counts


__all__ = ["challenge_dedup_key", "deduplicate_challenges", "summarize_challenge_severities"]
