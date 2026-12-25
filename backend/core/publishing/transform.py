"""Transform → published artifact adapter.

A published transform is a citable freeze of the authored content
(source_code, inputs, kind, scheduling config, test contracts) AND
its run/version provenance at publish time. Distinct from the
:class:`AssetVersion` history (which intentionally records every
edit) — a publication is a deliberately citable, few-per-transform
artifact.

The payload reuses the keys :func:`build_transform_snapshot` writes
so downstream consumers (citation generators, OAI-PMH, BagIt export)
can treat snapshot rows and publication rows interchangeably for
their text-extraction needs. Provenance fields the version snapshot
intentionally omits (``last_run_at``, ``version`` counter) ARE added
back here — a publication is the right place to capture the run
state because that's what an external citation needs to point at.

Like the document-workspace adapter, two source modes are supported:

- **Live** (default) — payload reflects the transform's current row
  state and most-recent run timestamp. The publish service records
  a fresh ``AssetVersion`` checkpoint and pins the publication to it.
- **Version-pinned** — caller passes ``source_version_id`` to point
  at an existing ``AssetVersion``. The payload's authored fields are
  rebuilt from that snapshot rather than live state, so the citation
  survives subsequent edits + scheduling changes. Run provenance
  still reflects the live row's ``last_run_at`` because a published
  version cites the recipe; the run record is mutable on purpose
  (operators rerun transforms on their own cadence, and the citation
  should reflect the most-recent successful run for that recipe).
"""

from __future__ import annotations

import uuid
from typing import Any, ClassVar

from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.core.publishing.base import PublishAdapter
from backend.models.assets.versions import AssetVersion
from backend.models.transforms import Transform
from backend.models.transforms.tests import TransformTest
from backend.modules.assets import AssetKind
from backend.modules.versions.snapshots.transform import build_transform_snapshot


class TransformPublishAdapter(PublishAdapter):
    """Freeze a transform's authored content + run provenance — or a
    stored snapshot — into a citable payload."""

    source_type: ClassVar[str] = "transform"
    schema_version: ClassVar[int] = 1

    def build_snapshot(
        self,
        session: Session,
        source_id: uuid.UUID,
        *,
        project_id: uuid.UUID,
        source_version_id: uuid.UUID | None = None,
        actor: AuthUser | None = None,
    ) -> tuple[dict[str, Any], str]:
        transform = session.get(Transform, source_id)
        if transform is None or transform.project_id != project_id:
            raise LookupError(f"Transform {source_id} not found")

        if source_version_id is not None:
            return self._payload_from_version(session, transform, source_version_id)

        return self._payload_from_live(session, transform), transform.display_name

    def _payload_from_live(self, session: Session, transform: Transform) -> dict[str, Any]:
        """Build a payload from the transform's current row state.

        Delegates the authored-fields projection to
        :func:`build_transform_snapshot` so the publication payload
        and the version-history payload always carry the same shape.
        Adds publication-only fields (schema discriminators, run +
        version provenance, lifecycle timestamps, version_pin) on top.
        """
        tests = list(
            session.scalars(
                select(TransformTest)
                .where(col(TransformTest.transform_id) == transform.id)
                .order_by(col(TransformTest.name))
            ).all()
        )
        authored = build_transform_snapshot(transform, tests=tests)
        return {
            **authored,
            "schema_version": self.schema_version,
            "source_type": self.source_type,
            "transform_id": str(transform.id),
            "project_id": str(transform.project_id),
            # Run/version provenance — what J03 calls out specifically.
            # ``output`` from the snapshot already carries the
            # output-pointer projection; ``run`` adds last_run_at
            # which the snapshot intentionally omits because it's
            # scheduler state, not authored content.
            "run": {
                "last_run_at": (
                    transform.last_run_at.isoformat() if transform.last_run_at else None
                ),
            },
            "version": transform.version,
            "created_at": transform.created_at.isoformat(),
            "updated_at": transform.updated_at.isoformat(),
            "version_pin": None,
        }

    def _payload_from_version(
        self,
        session: Session,
        transform: Transform,
        version_id: uuid.UUID,
    ) -> tuple[dict[str, Any], str]:
        """Rebuild a payload from a stored ``AssetVersion`` snapshot.

        The version row MUST be a ``TRANSFORM`` snapshot for the same
        transform id — otherwise we'd let project A pin project B's
        version (or one transform pin another transform's version),
        silently widening the source-id check.
        """
        version = session.get(AssetVersion, version_id)
        if version is None:
            raise LookupError(f"Asset version {version_id} not found")
        if version.asset_kind != AssetKind.TRANSFORM.value:
            raise LookupError(
                f"Asset version {version_id} is kind {version.asset_kind!r}, "
                f"expected {AssetKind.TRANSFORM.value!r}"
            )
        if version.asset_id != transform.id:
            raise LookupError(
                f"Asset version {version_id} belongs to transform "
                f"{version.asset_id}, not {transform.id}"
            )

        # The version snapshot was created by build_transform_snapshot
        # at record time, so it already carries the canonical authored
        # projection. Spread it as-is rather than re-extracting fields
        # with subtly different fallback rules — that prevents silent
        # divergence between the version-history view and the
        # publication payload, and removes the freeze-defeating
        # ``or transform.field`` fallbacks.
        authored = version.snapshot or {}
        # ``display_name`` comes from the snapshot. If the snapshot
        # somehow lacks one (legacy or hand-edited rows), fall back to
        # the live transform name — but only on a real None, not on
        # an empty string, so a legitimately-empty stored name is
        # preserved.
        frozen_name_raw = authored.get("display_name")
        frozen_name = (
            str(frozen_name_raw) if frozen_name_raw is not None else transform.display_name
        )
        return (
            {
                **authored,
                "schema_version": self.schema_version,
                "source_type": self.source_type,
                "transform_id": str(transform.id),
                "project_id": str(transform.project_id),
                "display_name": frozen_name,
                # ``run`` + ``version`` come from the LIVE row —
                # operators rerun transforms on their own cadence and
                # the citation should reflect the most-recent
                # successful run for the recipe at publish time, not
                # a frozen one. See module docstring for why.
                "run": {
                    "last_run_at": (
                        transform.last_run_at.isoformat() if transform.last_run_at else None
                    ),
                },
                "version": transform.version,
                "created_at": transform.created_at.isoformat(),
                "updated_at": transform.updated_at.isoformat(),
                "version_pin": {
                    "asset_version_id": str(version.id),
                    "version_number": version.version_number,
                    "captured_at": version.created_at.isoformat(),
                    "label": version.label,
                },
            },
            frozen_name,
        )


__all__ = ["TransformPublishAdapter"]
