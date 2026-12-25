"""Record a mention on an entity row with one atomic statement.

Aliases and source documents are sorted sets and the mention count is a
counter. Reading them into the session, changing them and writing them back
loses a concurrent writer's update, so the row is updated in the database from
its own current values: two sessions merging into one entity both count.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import Session

from backend.models.knowledge.entities import Entity

_RECORD_MENTION = text(
    """
    UPDATE entities SET
        -- A new alias changes what the record shows, so it counts as an
        -- update. Another mention of a known name does not. The statement's
        -- own clock, not the transaction start, keeps it after earlier writes.
        updated_at = CASE
            WHEN CAST(:alias AS text) = ANY(coalesce(aliases, '{}')) THEN updated_at
            ELSE clock_timestamp() END,
        mention_count = mention_count + CASE
            WHEN CAST(:count AS boolean)
                 AND (CAST(:document AS text) IS NULL
                      OR NOT (CAST(:document AS text) = ANY(coalesce(source_documents, '{}'))))
            THEN 1 ELSE 0 END,
        aliases = ARRAY(
            SELECT alias FROM unnest(coalesce(aliases, '{}') || CAST(:alias AS text)) alias
            GROUP BY alias ORDER BY alias COLLATE "C"),
        source_documents = CASE WHEN CAST(:document AS text) IS NULL THEN source_documents ELSE
            ARRAY(SELECT document
                  FROM unnest(coalesce(source_documents, '{}') || CAST(:document AS text)) document
                  GROUP BY document ORDER BY document COLLATE "C") END
    WHERE id = :id
    RETURNING mention_count, aliases, source_documents, updated_at
    """
)


def record_mention(
    session: Session, entity: Entity, *, alias: str, document: str, count: bool
) -> None:
    """Add ``alias`` and ``document`` to the entity and count the mention.

    The mention counts when ``count`` is set and the document is new to the
    entity's current row. The session's copy of the entity takes the row's
    values without being marked changed.
    """

    row = session.execute(
        _RECORD_MENTION,
        {"id": entity.id, "alias": alias, "document": document or None, "count": count},
    ).one_or_none()
    if row is not None and isinstance(row[0], int):
        set_committed_value(entity, "mention_count", row[0])
        set_committed_value(entity, "aliases", list(row[1]))
        set_committed_value(entity, "source_documents", list(row[2]))
        set_committed_value(entity, "updated_at", row[3])
        return
    # The row is not in the database yet: apply the same rule to the session's copy.
    new_document = not document or document not in entity.source_documents
    entity.aliases = sorted({*entity.aliases, alias})
    if document:
        entity.source_documents = sorted({*entity.source_documents, document})
    if count and new_document:
        entity.mention_count += 1
