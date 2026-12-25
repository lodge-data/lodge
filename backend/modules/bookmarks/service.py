"""Per-user asset bookmark service.

Lets a signed-in user star / favorite any asset they can see,
with an optional free-text note. Bookmarks are per-user — they
do not share across collaborators on the same project (use
:class:`backend.models.assets.tags` for that).

Validation:
  - ``asset_kind`` must be a member of the
    :class:`backend.modules.assets.registry.AssetKind` enum.
  - The asset row must exist at bookmark time (so we don't
    silently create dangling pointers; cross-asset cascades
    handle subsequent deletions).
  - ``note`` is optional, max 512 chars; control chars are NOT
    stripped here because the field is stored verbatim and
    rendered through React's auto-escape (no HTML render path
    today).

Idempotency:
  - Re-bookmarking the same asset is a NO-OP: the existing row
    is returned and ``note`` is left unchanged. Updating the
    note on an existing bookmark uses ``bookmark_asset`` with
    ``update_note=True`` — without the flag the operation is
    pure idempotent. This avoids "I starred it twice" producing
    two rows under a future relaxed unique constraint.

Anti-enumeration:
  - All read paths scope strictly by ``user_id``. The
    endpoint layer + ``parse_actor`` ensure the caller can
    never read another user's bookmarks (no admin override).
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.assets.bookmarks import UserAssetBookmark
from backend.modules.assets.entity_merge_targets import presented_entity_ids
from backend.modules.assets.registry import AssetKind, model_for
from backend.modules.ontology.entity_survivors import foldable_members_of, ids_answering_for

logger = logging.getLogger(__name__)


_MAX_NOTE_LENGTH = 512
_MAX_LIST_LIMIT = 200


class InvalidBookmarkError(ValueError):
    """Raised when bookmark inputs fail validation: bad
    asset_kind, missing asset, oversized note. Endpoint maps
    to 422."""


class BookmarkAlreadyExistsError(ValueError):
    """Raised when ``bookmark_asset`` is called with
    ``update_note=False`` AND a non-None ``note`` that differs
    from the stored value. Endpoint maps to 409.

    Note semantics on an existing row:
      - ``note=None, update_note=False`` → no-op (silently
        preserves the existing note; the caller signaled "I
        don't care about the note, just keep me starred")
      - ``note="x", update_note=False`` (matches stored) →
        no-op, returns existing row
      - ``note="x", update_note=False`` (differs from stored) →
        raises this error so the caller sees the conflict
      - any combo with ``update_note=True`` → overwrites,
        including clearing the note via ``note=None``

    To CLEAR a note explicitly, pass ``note=None, update_note=True``."""


def _validate_asset_kind(asset_kind: str) -> str:
    """Coerce to the AssetKind enum + return the canonical
    string. Raises :class:`InvalidBookmarkError` on unknown
    kinds."""
    try:
        return AssetKind(asset_kind).value
    except ValueError as exc:
        raise InvalidBookmarkError(f"asset_kind {asset_kind!r} is not a known AssetKind") from exc


def _validate_note(note: Optional[str]) -> Optional[str]:
    if note is None:
        return None
    if not isinstance(note, str):
        raise InvalidBookmarkError(f"note must be a string; got {type(note).__name__}")
    cleaned = note.strip()
    if not cleaned:
        return None
    if len(cleaned) > _MAX_NOTE_LENGTH:
        raise InvalidBookmarkError(f"note length {len(cleaned)} exceeds {_MAX_NOTE_LENGTH}")
    return cleaned


def bookmark_asset(
    session: Session,
    *,
    user_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
    note: Optional[str] = None,
    update_note: bool = False,
    tenant_id: Optional[uuid.UUID] = None,
) -> UserAssetBookmark:
    """Create-or-return a bookmark row.

    Idempotent: if the row already exists, returns the existing
    row. If ``update_note`` is True the stored note is replaced
    with ``note`` (None to clear). If ``update_note`` is False
    and a different note was supplied, raises
    :class:`BookmarkAlreadyExistsError` so the caller can
    discover the existing note + decide whether to overwrite.

    Raises :class:`InvalidBookmarkError` on bad asset_kind /
    missing asset / oversized note."""
    canonical_kind = _validate_asset_kind(asset_kind)
    canonical_note = _validate_note(note)
    # Confirm the asset exists at bookmark time. Service-layer
    # integrity check — there's no FK on (asset_kind, asset_id)
    # because the asset_id targets one of N kind-specific tables.
    model = model_for(canonical_kind)
    asset = session.get(model, asset_id)
    if asset is None:
        raise InvalidBookmarkError(f"asset {canonical_kind}:{asset_id} not found")
    existing = session.scalar(
        select(UserAssetBookmark).where(
            col(UserAssetBookmark.user_id) == user_id,
            col(UserAssetBookmark.asset_kind) == canonical_kind,
            col(UserAssetBookmark.asset_id) == asset_id,
        )
    )
    if existing is not None:
        if update_note:
            existing.note = canonical_note
            session.add(existing)
            session.flush()
            return existing
        if canonical_note is not None and canonical_note != existing.note:
            raise BookmarkAlreadyExistsError(
                "bookmark exists with a different note; pass update_note=True to overwrite"
            )
        return existing
    row = UserAssetBookmark(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        user_id=user_id,
        asset_kind=canonical_kind,
        asset_id=asset_id,
        note=canonical_note,
    )
    # SAVEPOINT-isolate the insert attempt so an IntegrityError
    # rollback unwinds ONLY this row, not any prior unflushed
    # work the caller added to the session. ``begin_nested()``
    # is the SQLAlchemy savepoint primitive — its ``__exit__``
    # auto-rolls-back on exception, then we re-raise to fall
    # through to the race-recovery branch.
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError:
        # Concurrent insert — savepoint already rolled back; the
        # outer transaction (and any caller pre-work) is intact.
        # Re-fetch the winner row.
        winner = session.scalar(
            select(UserAssetBookmark).where(
                col(UserAssetBookmark.user_id) == user_id,
                col(UserAssetBookmark.asset_kind) == canonical_kind,
                col(UserAssetBookmark.asset_id) == asset_id,
            )
        )
        if winner is None:
            raise InvalidBookmarkError("bookmark insert race lost; retry")
        return winner
    return row


def unbookmark_asset(
    session: Session,
    *,
    user_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
) -> bool:
    """Delete a bookmark. Returns True if a row was deleted,
    False if the row didn't exist (idempotent — repeat unbookmark
    returns False without raising; endpoint maps False to 404
    only when the caller cares about the distinction).

    Anti-enumeration: scoped strictly by user_id, so a probe
    for another user's bookmark id is structurally impossible
    — the WHERE never matches."""
    canonical_kind = _validate_asset_kind(asset_kind)
    row = session.scalar(
        select(UserAssetBookmark).where(
            col(UserAssetBookmark.user_id) == user_id,
            col(UserAssetBookmark.asset_kind) == canonical_kind,
            col(UserAssetBookmark.asset_id) == asset_id,
        )
    )
    if row is None and canonical_kind == AssetKind.ENTITY.value:
        # The star shows on the survivor of a bookmarked duplicate, so the
        # survivor's id reaches that bookmark to remove it.
        row = session.scalar(
            select(UserAssetBookmark).where(
                col(UserAssetBookmark.user_id) == user_id,
                col(UserAssetBookmark.asset_kind) == canonical_kind,
                col(UserAssetBookmark.asset_id).in_(ids_answering_for(session, entity_id=asset_id)),
            )
        )
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True


def is_bookmarked(
    session: Session,
    *,
    user_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
) -> bool:
    """Cheap existence check for the workspace UI's star icon.
    No raise on bad asset_kind — returns False for unknown
    kinds so the caller doesn't have to validate separately.

    An entity counts as bookmarked when its own bookmark or a bookmark on a
    duplicate merged into it exists (``ids_answering_for``)."""
    try:
        canonical_kind = _validate_asset_kind(asset_kind)
    except InvalidBookmarkError:
        return False
    asset_ids = (
        ids_answering_for(session, entity_id=asset_id)
        if canonical_kind == AssetKind.ENTITY.value
        else [asset_id]
    )
    row = session.scalar(
        select(UserAssetBookmark.id)
        .where(
            col(UserAssetBookmark.user_id) == user_id,
            col(UserAssetBookmark.asset_kind) == canonical_kind,
            col(UserAssetBookmark.asset_id).in_(asset_ids),
        )
        .limit(1)
    )
    return row is not None


def bookmark_statuses_for_refs(
    session: Session,
    *,
    user_id: uuid.UUID,
    refs: list[tuple[str, uuid.UUID]],
) -> dict[tuple[str, uuid.UUID], bool]:
    """Batch existence check across multiple ``(asset_kind,
    asset_id)`` pairs. Returns a dict keyed by the input ref so
    callers preserve their own ordering for rendering.

    A workspace listing N assets currently fires N
    ``GET /assets/{kind}/{id}/bookmark-status`` calls — the batch
    endpoint that consumes this collapses to one round-trip.
    Empty input short-circuits to ``{}`` with zero DB load.

    Unknown ``asset_kind`` values resolve to ``False`` (matches
    :func:`is_bookmarked`'s posture). Out-of-allowlist refs land
    in the result dict so the caller can render "no, not
    bookmarked" without a separate validation pass."""
    if not refs:
        return {}
    # Partition: refs whose kind is known (queryable) vs unknown
    # (resolve to False without touching the DB). Doing this in
    # Python avoids generating a query that would never match.
    canonical_refs: list[tuple[str, uuid.UUID]] = []
    out: dict[tuple[str, uuid.UUID], bool] = {}
    for ref in refs:
        kind, asset_id = ref
        try:
            canonical_kind = _validate_asset_kind(kind)
        except InvalidBookmarkError:
            out[ref] = False
            continue
        canonical_refs.append((canonical_kind, asset_id))
    if not canonical_refs:
        return out
    # Single SQL: WHERE (asset_kind, asset_id) IN ((k1,id1), (k2,id2), ...).
    # Tuple-IN is supported by Postgres + SQLite via SQLAlchemy's
    # ``tuple_()`` constructor.
    from sqlalchemy import tuple_

    stmt = select(
        UserAssetBookmark.asset_kind,
        UserAssetBookmark.asset_id,
    ).where(
        col(UserAssetBookmark.user_id) == user_id,
        tuple_(UserAssetBookmark.asset_kind, UserAssetBookmark.asset_id).in_(canonical_refs),
    )
    bookmarked: set[tuple[str, uuid.UUID]] = {
        (kind, asset_id) for kind, asset_id in session.execute(stmt).all()
    }
    bookmarked |= _bookmarked_through_duplicates(session, user_id, canonical_refs)
    # Re-key the result dict against the original (pre-canonical)
    # input refs so the caller's input shape round-trips. The
    # canonical-vs-raw distinction matters for AssetKind aliases —
    # if a future kind has multiple accepted spellings, a future
    # caller's input string is preserved verbatim.
    for ref in refs:
        if ref in out:
            continue  # unknown kind, already False
        kind, asset_id = ref
        canonical_kind = _validate_asset_kind(kind)
        out[ref] = (canonical_kind, asset_id) in bookmarked
    return out


def _bookmarked_through_duplicates(
    session: Session,
    user_id: uuid.UUID,
    refs: list[tuple[str, uuid.UUID]],
) -> set[tuple[str, uuid.UUID]]:
    """Entity refs the user bookmarked through a duplicate merged into them."""
    entity_ids = [asset_id for kind, asset_id in refs if kind == AssetKind.ENTITY.value]
    members = foldable_members_of(session, canonical_ids=entity_ids)
    if not members:
        return set()
    starred_members = set(
        session.scalars(
            select(UserAssetBookmark.asset_id).where(
                col(UserAssetBookmark.user_id) == user_id,
                col(UserAssetBookmark.asset_kind) == AssetKind.ENTITY.value,
                col(UserAssetBookmark.asset_id).in_(
                    [member for ids in members.values() for member in ids]
                ),
            )
        )
    )
    return {
        (AssetKind.ENTITY.value, survivor)
        for survivor, ids in members.items()
        if starred_members.intersection(ids)
    }


def list_user_bookmarks(
    session: Session,
    *,
    user_id: uuid.UUID,
    asset_kind: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[UserAssetBookmark]:
    """List bookmarks for a user, newest first.

    ``asset_kind`` filter narrows to one kind. ``limit`` capped
    at :data:`_MAX_LIST_LIMIT` to bound response size — the
    workspace UI paginates, an external integration that wants
    everything iterates."""
    if limit < 1:
        limit = 1
    if limit > _MAX_LIST_LIMIT:
        limit = _MAX_LIST_LIMIT
    if offset < 0:
        offset = 0
    stmt = (
        select(UserAssetBookmark)
        .where(col(UserAssetBookmark.user_id) == user_id)
        .order_by(col(UserAssetBookmark.created_at).desc())
    )
    if asset_kind is not None:
        try:
            canonical_kind = _validate_asset_kind(asset_kind)
        except InvalidBookmarkError:
            return []
        stmt = stmt.where(col(UserAssetBookmark.asset_kind) == canonical_kind)
        if canonical_kind != AssetKind.ENTITY.value:
            return list(session.scalars(stmt.limit(limit).offset(offset)))
    return _presented_on_survivors(session, list(session.scalars(stmt)))[offset : offset + limit]


def _presented_on_survivors(
    session: Session, rows: list[UserAssetBookmark]
) -> list[UserAssetBookmark]:
    """Rows with a bookmark on a merged-away entity presented as the survivor's.

    The survivor appears once, at the position of its own bookmark when the
    user starred it too. A restricted duplicate keeps its own row
    (``fold_targets``). The presented row is a detached copy: the stored
    bookmark keeps pointing at the duplicate.
    """
    target = presented_entity_ids(
        session, (row.asset_id for row in rows if row.asset_kind == AssetKind.ENTITY.value)
    )
    presented: dict[tuple[str, uuid.UUID], UserAssetBookmark] = {}
    for row in rows:
        is_entity = row.asset_kind == AssetKind.ENTITY.value
        asset_id = target.get(row.asset_id, row.asset_id) if is_entity else row.asset_id
        key = (row.asset_kind, asset_id)
        if key in presented and row.asset_id != asset_id:
            continue
        presented[key] = (
            row
            if row.asset_id == asset_id
            else UserAssetBookmark(
                id=row.id,
                tenant_id=row.tenant_id,
                project_branch_id=row.project_branch_id,
                user_id=row.user_id,
                asset_kind=row.asset_kind,
                asset_id=asset_id,
                note=row.note,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
        )
    return list(presented.values())


__all__ = [
    "BookmarkAlreadyExistsError",
    "InvalidBookmarkError",
    "bookmark_asset",
    "is_bookmarked",
    "list_user_bookmarks",
    "unbookmark_asset",
]
