"""Bounded identity ambiguity for simulated sensor detections."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

MAX_CANDIDATE_SETS = 16
MAX_IDENTITY_CANDIDATES = 32


@dataclass(frozen=True)
class IdentityCandidate:
    entity_id: str
    likelihood: float

    def report(self) -> dict[str, Any]:
        return {"entity_id": self.entity_id, "likelihood": self.likelihood}


@dataclass(frozen=True)
class IdentityCandidateSet:
    detection_id: str
    candidates: tuple[IdentityCandidate, ...]

    def report(self) -> dict[str, Any]:
        return {
            "detection_id": self.detection_id,
            "candidates": [candidate.report() for candidate in self.candidates],
        }


@dataclass(frozen=True)
class IdentityModelConfig:
    candidate_sets: tuple[IdentityCandidateSet, ...]

    def candidate_set_for(self, entity_id: str) -> IdentityCandidateSet | None:
        return next(
            (
                row
                for row in self.candidate_sets
                if entity_id in {candidate.entity_id for candidate in row.candidates}
            ),
            None,
        )

    def report(self) -> dict[str, Any]:
        return {
            "kind": "configured_candidate_sets_v1" if self.candidate_sets else "none",
            "candidate_sets": [row.report() for row in self.candidate_sets],
        }


def parse_identity_model(raw: object, *, scene_entity_ids: set[str]) -> IdentityModelConfig:
    if raw is None:
        return IdentityModelConfig(candidate_sets=())
    if not isinstance(raw, dict) or set(raw) != {"candidate_sets"}:
        raise ValueError("line-of-sight identity model requires only candidate_sets")
    rows = raw["candidate_sets"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CANDIDATE_SETS:
        raise ValueError(
            f"line-of-sight identity model requires 1-{MAX_CANDIDATE_SETS} candidate sets"
        )
    candidate_sets = tuple(_candidate_set(row, scene_entity_ids) for row in rows)
    detection_ids = [row.detection_id for row in candidate_sets]
    if len(detection_ids) != len(set(detection_ids)):
        raise ValueError("line-of-sight identity detection ids must be unique")
    entity_ids = [candidate.entity_id for row in candidate_sets for candidate in row.candidates]
    if len(entity_ids) != len(set(entity_ids)):
        raise ValueError("line-of-sight identity candidate sets must not overlap")
    return IdentityModelConfig(candidate_sets=candidate_sets)


def apply_identity_model(
    observation: dict[str, Any],
    candidate_set: IdentityCandidateSet | None,
) -> None:
    if candidate_set is None:
        return
    if "entity_id" not in observation:
        raise ValueError("sensor observation has no source identity to obscure")
    observation.pop("entity_id")
    observation["observation_kind"] = "ambiguous"
    observation["detection_id"] = candidate_set.detection_id
    observation["identity_candidates"] = [
        candidate.report() for candidate in candidate_set.candidates
    ]


def _candidate_set(raw: object, scene_entity_ids: set[str]) -> IdentityCandidateSet:
    if not isinstance(raw, dict) or set(raw) != {"detection_id", "candidates"}:
        raise ValueError("identity candidate set has unsupported fields")
    detection_id = raw["detection_id"]
    if not isinstance(detection_id, str) or not 1 <= len(detection_id) <= 128:
        raise ValueError("identity candidate set requires a bounded detection id")
    rows = raw["candidates"]
    if not isinstance(rows, list) or not 2 <= len(rows) <= MAX_IDENTITY_CANDIDATES:
        raise ValueError(
            f"identity candidate set requires 2-{MAX_IDENTITY_CANDIDATES} candidates"
        )
    candidates = tuple(_candidate(row, scene_entity_ids) for row in rows)
    entity_ids = [candidate.entity_id for candidate in candidates]
    if len(entity_ids) != len(set(entity_ids)):
        raise ValueError("identity candidate set cannot repeat an entity")
    if not math.isclose(
        sum(candidate.likelihood for candidate in candidates),
        1.0,
        rel_tol=0.0,
        abs_tol=1e-9,
    ):
        raise ValueError("identity candidate likelihoods must sum to one")
    return IdentityCandidateSet(detection_id=detection_id, candidates=candidates)


def _candidate(raw: object, scene_entity_ids: set[str]) -> IdentityCandidate:
    if not isinstance(raw, dict) or set(raw) != {"entity_id", "likelihood"}:
        raise ValueError("identity candidate has unsupported fields")
    entity_id = raw["entity_id"]
    if not isinstance(entity_id, str) or entity_id not in scene_entity_ids:
        raise ValueError("identity candidate is outside the frozen world")
    likelihood = raw["likelihood"]
    if isinstance(likelihood, bool):
        raise ValueError("identity candidate likelihood must be numeric")
    numeric_likelihood = float(likelihood)
    if not math.isfinite(numeric_likelihood) or not 0 <= numeric_likelihood <= 1:
        raise ValueError("identity candidate likelihood must be between zero and one")
    return IdentityCandidate(entity_id=entity_id, likelihood=numeric_likelihood)


__all__ = [
    "IdentityCandidateSet",
    "IdentityModelConfig",
    "apply_identity_model",
    "parse_identity_model",
]
