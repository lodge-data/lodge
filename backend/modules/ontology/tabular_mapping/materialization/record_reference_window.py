"""Identifier targets named through another record's claim, one write window at a time.

See ``tabular_mapping.identifier_relationships``: an entry whose cells hold record
ids reads, for each id, the value that record claims in the entry's namespace,
then matches targets by that value exactly as an ordinary identifier entry does.

Each window costs a fixed number of set-based queries: the referenced records
that exist and may be read, their survivors, the claims of both, and then the
target lookup of ``IdentifierTargetWindow``. Nothing is read per row.

The referenced records are read on their project's Main. In another project
they are matched only as far as the people the run acts for may read them
(``foreign_target_access``). An archived record still names its value: the
column records which record the row meant, and archiving revokes no claim.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import TYPE_CHECKING, Any

from sqlmodel import Session, col, select

from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.tabular_mapping.common import _tenant_filter
from backend.modules.ontology.tabular_mapping.materialization.identifier_targets import LIVE_CLAIM
from backend.modules.ontology.tabular_mapping.materialization.keys import _chunked_uuids
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    readable_entities_only,
)
from backend.modules.ontology.tabular_mapping.materialization.target_errors import (
    RelationshipTargetResolutionError,
)

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.identifier_links import (
        IdentifierTargetWindow,
    )

#: Why the record a cell names gives no value, kept per window.
_NOT_A_RECORD_ID = "not a record id"


def _record_id(identity: tuple[Any, ...]) -> uuid.UUID | None:
    """The record id one cell names, or ``None`` when the cell is blank or not an id."""

    if len(identity) != 1 or identity[0] in (None, ""):
        return None
    try:
        return uuid.UUID(str(identity[0]).strip())
    except ValueError:
        return None


class ReferencedIdentifierWindow:
    """Targets of cells holding record ids, through those records' claims."""

    releases_windows = True

    def __init__(
        self,
        session: Session,
        *,
        targets: "IdentifierTargetWindow",
        namespace: str,
        record_type: str,
        record_project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        readable_tuple_ids: frozenset[uuid.UUID] | None,
        discloses_record_reasons: bool,
    ) -> None:
        self._session = session
        self._targets = targets
        self._namespace = namespace
        self._record_type = record_type
        self._record_project_id = record_project_id
        self._tenant_id = tenant_id
        # The referenced records of another project match only what the run may read.
        self._readable_tuple_ids = readable_tuple_ids
        # Reasons about the run's own records may be reported with their ids.
        self._discloses_record_reasons = discloses_record_reasons
        self._values: dict[uuid.UUID, str] = {}
        self._record_reasons: dict[uuid.UUID, str] = {}

    def normalized_identity(self, identity: tuple[Any, ...]) -> tuple[Any, ...] | None:
        """The record id one cell names, in canonical form."""

        record_id = _record_id(identity)
        return None if record_id is None else (str(record_id),)

    def prefetch(self, identities: set[tuple[Any, ...]]) -> None:
        if self._values or self._record_reasons:
            raise RelationshipTargetResolutionError("record reference window was not released")
        record_ids = {
            record_id for identity in identities if (record_id := _record_id(identity)) is not None
        }
        if not record_ids:
            return
        with owner_main_scope(self._record_project_id, self._session):
            values = self._claimed_values(record_ids)
        for key in record_ids:
            claimed = values.get(key)
            if claimed is None:
                self._record_reasons[key] = f"no readable {self._record_type} record has this id"
            elif len(claimed) == 0:
                self._record_reasons[key] = (
                    f"the {self._record_type} record holds no {self._namespace}"
                )
            elif len(claimed) > 1:
                self._record_reasons[key] = (
                    f"ambiguous: the {self._record_type} record holds {len(claimed)} "
                    f"different {self._namespace} values"
                )
            else:
                self._values[key] = next(iter(claimed))
        self._targets.prefetch({(value,) for value in self._values.values()})

    def _claimed_values(self, record_ids: set[uuid.UUID]) -> dict[uuid.UUID, set[str]]:
        """Each readable referenced record's distinct claim values; absent when unreadable."""

        readable = self._readable_records(record_ids)
        survivor_of = survivor_ids(
            self._session, project_id=self._record_project_id, entity_ids=readable
        )
        # A merged-away record answers through its survivor too, when that is readable.
        survivors = set(survivor_of.values()) - readable
        readable |= self._readable_records(survivors, any_type=True)
        claims = self._claims(set(survivor_of) | (set(survivor_of.values()) & readable))
        return {
            record_id: claims.get(record_id, set()) | claims.get(survivor, set())
            for record_id, survivor in survivor_of.items()
        }

    def _readable_records(
        self, record_ids: set[uuid.UUID], *, any_type: bool = False
    ) -> set[uuid.UUID]:
        found: set[uuid.UUID] = set()
        for chunk in _chunked_uuids(record_ids, 5000):
            stmt = (
                select(Entity.id)
                .where(col(Entity.project_id) == self._record_project_id)
                .where(col(Entity.id).in_(chunk))
            )
            if not any_type:
                stmt = stmt.where(col(Entity.entity_type) == self._record_type)
            stmt = readable_entities_only(
                _tenant_filter(stmt, Entity, self._tenant_id), self._readable_tuple_ids
            )
            found.update(self._session.exec(stmt).all())
        return found

    def _claims(self, holders: set[uuid.UUID]) -> dict[uuid.UUID, set[str]]:
        claims: dict[uuid.UUID, set[str]] = defaultdict(set)
        for chunk in _chunked_uuids(holders, 5000):
            stmt = (
                select(EntityIdentifierClaim.entity_id, EntityIdentifierClaim.normalized_value)
                .where(col(EntityIdentifierClaim.project_id) == self._record_project_id)
                .where(col(EntityIdentifierClaim.namespace_name) == self._namespace)
                .where(*LIVE_CLAIM)
                .where(col(EntityIdentifierClaim.entity_id).in_(chunk))
            )
            stmt = _tenant_filter(stmt, EntityIdentifierClaim, self._tenant_id)
            for entity_id, value in self._session.execute(stmt):
                claims[entity_id].add(str(value))
        return claims

    def get(self, identity: tuple[Any, ...], default: Any = None) -> Any:
        key = _record_id(identity)
        if key is None:
            return default
        if key in self._record_reasons:
            return default
        if key not in self._values:
            raise RelationshipTargetResolutionError(
                "record reference was not prefetched for this window"
            )
        return self._targets.get((self._values[key],), default)

    def record_reason(self, identity: tuple[Any, ...]) -> str | None:
        """Why the record a cell names gives no value; ``None`` once it gave one."""

        key = _record_id(identity)
        if key is None:
            return _NOT_A_RECORD_ID
        return self._record_reasons.get(key)

    def discloses_reason(self, identity: tuple[Any, ...]) -> bool:
        """Whether this cell's failure is about the run's own records, so may name them."""

        return self._discloses_record_reasons and self.record_reason(identity) is not None

    def unresolved_reason(self, identity: tuple[Any, ...]) -> str:
        """Why a cell of the current window links to nothing."""

        key = _record_id(identity)
        if key is None:
            return _NOT_A_RECORD_ID
        if key in self._record_reasons:
            return self._record_reasons[key]
        return self._targets.unresolved_reason((self._values[key],))

    def __len__(self) -> int:
        return len(self._targets)

    def release_window(self) -> None:
        self._values.clear()
        self._record_reasons.clear()
        self._targets.release_window()


__all__ = ["ReferencedIdentifierWindow"]
