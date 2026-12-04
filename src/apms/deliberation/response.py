"""PCAP Stage 3 challenge-response reconciliation helpers (Deliverable D2.11)."""

from __future__ import annotations

from collections.abc import Sequence

from apms.deliberation.schemas import Challenge, ChallengeResponse, InvestmentProposal


def reconcile_challenge_responses(
    challenges: Sequence[Challenge],
    responses: Sequence[ChallengeResponse],
    revised_proposal: InvestmentProposal | None = None,
) -> tuple[list[Challenge], list[Challenge]]:
    """Partition challenges into (resolved, unresolved) against PM responses and v2 revision."""
    resp_map = {r.challenge_id: r for r in responses}
    resolved: list[Challenge] = []
    unresolved: list[Challenge] = []

    for ch in challenges:
        resp = resp_map.get(ch.challenge_id)
        if resp is None:
            if ch.severity == "LOW":
                resolved.append(ch)
            else:
                unresolved.append(ch)
            continue

        if resp.response_type == "ACCEPT" and not resp.unresolved:
            if ch.recommended_action in {"REDUCE_QUANTITY", "SUBSTITUTE_INSTRUMENT"}:
                if revised_proposal is not None:
                    resolved.append(ch)
                else:
                    unresolved.append(ch)
            else:
                resolved.append(ch)
        elif resp.response_type == "CONTEST" and not resp.unresolved and ch.severity in {"MODERATE", "LOW"}:
            resolved.append(ch)
        else:
            unresolved.append(ch)

    return resolved, unresolved


__all__ = ["reconcile_challenge_responses"]
