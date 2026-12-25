"""The contract's candidate lanes for one pass, built in one place.

A within-project pass and a cross-project pass run the same lanes: SQL blocks,
``name_trigram``, ``name_abbreviation`` and ``embedding_ann``. ``BlockingLanes``
binds one pass's run, contract, source policy, type scope and, for a
cross-project pass, its ``CrossProjectSides``, and builds each lane's pairs for
one shard. Each pass keeps its own driver (checkpointing and scoring within a
project, link adjudication across projects), but neither builds a lane itself.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
    _blocked_candidate_pairs_from_db,
    estimate_blocked_pair_upper_bound,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    CrossProjectSides,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_lane import (
    _embedding_candidate_result,
)
from backend.modules.ontology.identity_resolution.candidates.name_abbreviation_lane import (
    name_abbreviation_enabled,
    name_abbreviation_pairs,
    name_abbreviation_top_k,
)
from backend.modules.ontology.identity_resolution.candidates.name_trigram_blocking import (
    name_trigram_threshold,
    name_trigram_top_k,
)
from backend.modules.ontology.identity_resolution.candidates.name_trigram_lane import (
    name_trigram_shard_pairs,
)
from backend.modules.ontology.identity_resolution.candidates.source_contract_policy import (
    CandidateSourceContractPolicy,
)
from backend.modules.ontology.identity_resolution.candidates.sql_blocking_lane import (
    MAX_SPLINK_CANDIDATE_PAIRS,
)
from backend.modules.ontology.identity_resolution.type_scope import TypeCandidateScope

EMBEDDING_ANN_RULE = "embedding_ann"


@dataclass(frozen=True)
class BlockingLanes:
    """One pass's lanes: the run's project and type scope, against itself or ``cross``."""

    session: Session
    run: EntityResolutionRun
    contract: EntityResolutionContract
    settings: dict[str, Any]
    policy: CandidateSourceContractPolicy
    #: The run's entity type: the contract's within a project, the link's source type across.
    entity_type_name: str
    scope: TypeCandidateScope
    max_block_size: int
    cross: CrossProjectSides | None = None

    @property
    def trigram_threshold(self) -> float | None:
        return name_trigram_threshold(self.settings)

    @property
    def abbreviation_enabled(self) -> bool:
        return name_abbreviation_enabled(self.settings)

    @property
    def embedding_enabled(self) -> bool:
        return EMBEDDING_ANN_RULE in (self.settings.get("blocking_rules") or [])

    def sql_pair_upper_bound(self) -> int:
        """A cheap bound on the SQL blocks' pairs, which sizes their shards."""

        return estimate_blocked_pair_upper_bound(
            self.session,
            entity_type_name=self.entity_type_name,
            weak_namespaces=self.policy.blocking_namespaces,
            cannot_link_rules=self.policy.blocking_property_rules,
            max_block_size=self.max_block_size,
            **self._pass(),
        )

    def sql_shard(self, shard_index: int, shard_count: int) -> BlockedCandidatePairsResult:
        return _blocked_candidate_pairs_from_db(
            self.session,
            entity_type_name=self.entity_type_name,
            weak_namespaces=self.policy.blocking_namespaces,
            cannot_link_rules=self.policy.blocking_property_rules,
            max_block_size=self.max_block_size,
            max_candidate_pairs=MAX_SPLINK_CANDIDATE_PAIRS,
            shard_count=shard_count,
            shard_index=shard_index,
            **self._pass(),
        )

    def trigram_shard(self, shard_index: int, shard_count: int) -> BlockedCandidatePairsResult:
        threshold = self.trigram_threshold
        if threshold is None:
            raise ValueError("the contract does not enable name_trigram")
        return name_trigram_shard_pairs(
            self.session,
            threshold=threshold,
            top_k=name_trigram_top_k(self.settings),
            shard_count=shard_count,
            shard_index=shard_index,
            property_rules=self.policy.blocking_property_rules,
            **self._pass(),
        )

    def abbreviation(self) -> BlockedCandidatePairsResult:
        return name_abbreviation_pairs(
            self.session, top_k=name_abbreviation_top_k(self.settings), **self._pass()
        )

    def embedding_shard(
        self,
        shard_index: int,
        shard_count: int,
        *,
        safety_cap_multiplier: int = 1,
        source_frontier_entity_ids: set[uuid.UUID] | None = None,
        excluded_pair_keys: Collection[str] | None = None,
        verified_contexts: set[str] | None = None,
    ) -> BlockedCandidatePairsResult | None:
        return _embedding_candidate_result(
            self.session,
            run=self.run,
            contract=self.contract,
            settings=self.settings,
            scope=self.scope,
            safety_cap_multiplier=safety_cap_multiplier,
            source_frontier_entity_ids=source_frontier_entity_ids,
            excluded_pair_keys=excluded_pair_keys,
            shard_count=shard_count,
            shard_index=shard_index,
            verified_contexts=verified_contexts,
            cross=self.cross,
        )

    def _pass(self) -> dict[str, Any]:
        return {
            "tenant_id": self.run.tenant_id,
            "project_id": self.run.project_id,
            "scope": self.scope,
            "cross": self.cross,
        }


__all__ = ["EMBEDDING_ANN_RULE", "BlockingLanes"]
