"""Turn the values a rule produces into the keys of its dimension."""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from sqlmodel import Session

from backend.modules.permissions.data_access.rules import Scalar
from backend.modules.permissions.data_access.vocabulary import ValueNormalizer, ensure_key


class KeyResolver:
    """Finds, or creates, the key for each value.

    A value no key exists for yet is a new athlete or department, so the key is
    created: a record then requires a key nobody holds yet, which hides it until a
    grant names it, rather than leaving it open. Unusable values (empty strings)
    produce no key.
    """

    def __init__(self, session: Session, project_id: uuid.UUID) -> None:
        self._session = session
        self._project = project_id
        self._cache: dict[tuple[uuid.UUID, str], uuid.UUID] = {}
        self._normalize = ValueNormalizer(session, project_id)

    def __call__(
        self, wanted: Mapping[uuid.UUID, tuple[Scalar, ...]]
    ) -> Mapping[uuid.UUID, frozenset[uuid.UUID]]:
        resolved: dict[uuid.UUID, frozenset[uuid.UUID]] = {}
        for dimension_id, values in wanted.items():
            keys: set[uuid.UUID] = set()
            for value in values:
                text_value = str(value).strip()
                if not text_value:
                    continue
                normalized = self._normalize(dimension_id, text_value)
                cache_key = (dimension_id, normalized)
                if cache_key not in self._cache:
                    self._cache[cache_key] = ensure_key(
                        self._session, self._project, dimension_id, normalized, name=text_value
                    )
                keys.add(self._cache[cache_key])
            resolved[dimension_id] = frozenset(keys)
        return resolved
