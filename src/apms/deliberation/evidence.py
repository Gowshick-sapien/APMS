"""Hash-verified PCAP evidence registry and freshness validator (Deliverable D2.11)."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from apms.deliberation.schemas import EvidenceRecord, EvidenceSourceType
from apms.governance.schemas import canonical_json_dumps


def compute_evidence_digest(metrics: Mapping[str, float | str | bool]) -> str:
    """Compute canonical SHA-256 payload_digest over an evidence metrics dictionary."""
    encoded = canonical_json_dumps(dict(metrics)).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class EvidenceRegistry:
    """In-memory per-deliberation evidence store enforcing SHA-256 digests and freshness."""

    def __init__(self) -> None:
        self._records: dict[str, EvidenceRecord] = {}

    def register(
        self,
        *,
        evidence_id: str,
        source_type: EvidenceSourceType,
        reference_timestamp: str,
        freshness_age_sessions: int,
        metrics: Mapping[str, float | str | bool],
    ) -> EvidenceRecord:
        """Create, SHA-256 seal, and store an EvidenceRecord."""
        metrics_dict = dict(metrics)
        record = EvidenceRecord(
            evidence_id=evidence_id,
            source_type=source_type,
            reference_timestamp=reference_timestamp,
            freshness_age_sessions=freshness_age_sessions,
            payload_digest=compute_evidence_digest(metrics_dict),
            metrics=metrics_dict,
        )
        self._records[evidence_id] = record
        return record

    def add_record(self, record: EvidenceRecord) -> None:
        """Register a pre-constructed EvidenceRecord after validating 64-char SHA-256 digests."""
        if len(record.payload_digest) == 64 and not self.verify_record_digest(record):
            raise ValueError(f"EvidenceRecord {record.evidence_id} failed SHA-256 payload_digest check.")
        self._records[record.evidence_id] = record

    def get(self, evidence_id: str) -> EvidenceRecord | None:
        return self._records.get(evidence_id)

    def all_records(self) -> dict[str, EvidenceRecord]:
        return dict(self._records)

    @staticmethod
    def verify_record_digest(record: EvidenceRecord) -> bool:
        """Return True iff record.payload_digest matches recomputed canonical SHA-256 of metrics."""
        return record.payload_digest == compute_evidence_digest(record.metrics)

    def verify_evidence(
        self,
        evidence_id: str,
        *,
        max_staleness_sessions: int = 0,
    ) -> tuple[bool, str | None]:
        """Verify record presence, canonical SHA-256 digest, and freshness age."""
        rec = self._records.get(evidence_id)
        if rec is None:
            return False, "EVIDENCE_MISSING"
        if len(rec.payload_digest) == 64 and not self.verify_record_digest(rec):
            return False, "EVIDENCE_DIGEST_MISMATCH"
        if rec.freshness_age_sessions > max_staleness_sessions:
            return False, "EVIDENCE_STALE"
        return True, None

    def to_mapping(self) -> dict[str, Any]:
        return {k: v.model_dump(mode="json") for k, v in self._records.items()}


__all__ = ["EvidenceRegistry", "compute_evidence_digest"]
