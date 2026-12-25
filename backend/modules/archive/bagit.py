"""BagIt (RFC 8493) bundle generator.

Produces a standards-compliant BagIt "bag" as a single ZIP file
containing a project's archival payload + the four required tag
files (``bagit.txt``, ``bag-info.txt``, ``manifest-sha256.txt``,
``tagmanifest-sha256.txt``).

The payload layout the research deployment ships:

::

    <project-slug>/
      bagit.txt
      bag-info.txt
      manifest-sha256.txt
      tagmanifest-sha256.txt
      data/
        project.json            — name, description, owner display
        irb.json                — validated IRB metadata (if any)
        manifest.json           — asset counts per kind
        dmp/
          nsf.md
          nih.md
        publications/
          <pub-id>.json         — frozen PublishedDataset + citation
        reports/
          <report-id>.json      — title + markdown + asset refs
          <report-id>.md        — raw markdown body for readability

Consumers (Library of Congress bagit-python CLI, LOCKSS crawlers,
Dataverse bulk ingester) validate the bag by re-hashing every
payload file against ``manifest-sha256.txt`` and every tag file
against ``tagmanifest-sha256.txt``. Any corruption during transfer
fails validation loudly.

Design notes:

- **SHA-256 only.** MD5 has been deprecated for new bags since
  2013; SHA-512 adds CPU cost with no meaningful security gain for
  integrity of non-adversarial payloads. Single-algorithm bag
  keeps tag files simple.
- **Pure ZIP, no extra dependencies.** A bag is just files +
  text; stdlib ``zipfile`` + ``hashlib`` is sufficient. The
  python-bagit CLI expects a directory tree but accepts a ZIP
  containing the same layout (every consumer we care about
  unzips first).
- **POSIX newlines** (``\\n``) throughout. BagIt spec allows
  either CRLF or LF; LF keeps the tag files diff-clean on Linux
  archive servers and matches what bagit-python emits.
- **Paths use forward slashes** inside the ZIP regardless of
  host OS — ``zipfile`` normalizes, but the manifest lines must
  match what a consumer computes after unzip, which is always
  POSIX form.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import uuid
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.documents.reports import Report
from backend.models.projects.projects import IrbMetadata, Project
from backend.models.publishing import PublishedDataset
from backend.modules.assets import AssetKind, gallery_visible_kinds, model_for
from backend.modules.dmp import (
    gather_dmp_context,
    render_nih_dmsp_markdown,
    render_nsf_dmp_markdown,
)
from backend.modules.permissions.data_access.export_admission import require_export


@dataclass(frozen=True)
class BagItFile:
    """One payload file inside the bag's ``data/`` tree.

    ``relative_path`` is the POSIX-form path relative to the bag's
    ``data/`` root (no leading slash, no ``data/`` prefix). The
    serializer prepends ``data/`` when it writes the file into the
    ZIP and when it computes the manifest line.

    **Zip-slip guard**: the path is validated in ``__post_init__``
    so a crafted value like ``../../../etc/passwd`` can't reach a
    ZIP archive member and then traverse on a naive consumer's
    unzip. Caller-side guards (UUID-derived paths in the gather
    step) are the first line of defense; this is the last.
    """

    relative_path: str
    content: bytes

    def __post_init__(self) -> None:
        path = self.relative_path
        if not path:
            raise ValueError("BagItFile relative_path must not be empty")
        if path.startswith("/") or path.startswith("\\"):
            raise ValueError(f"BagItFile relative_path must be relative (not absolute): {path!r}")
        # ``..`` as a path segment is the zip-slip pivot. Split on
        # both separators so a caller can't smuggle traversal via
        # Windows-style backslashes on a Windows host.
        segments = path.replace("\\", "/").split("/")
        if any(seg == ".." for seg in segments):
            raise ValueError(f"BagItFile relative_path must not contain '..': {path!r}")
        if any("\x00" in seg or "\n" in seg or "\r" in seg for seg in segments):
            raise ValueError(f"BagItFile relative_path must not contain NUL/CR/LF: {path!r}")


@dataclass(frozen=True)
class BagItBundle:
    """A self-contained archival bag ready to serialize to ZIP."""

    slug: str  # top-level directory name inside the ZIP
    files: tuple[BagItFile, ...]
    bag_info: dict[str, str]


_BAGIT_DECLARATION = "BagIt-Version: 1.0\nTag-File-Character-Encoding: UTF-8\n"


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _render_bag_info(info: dict[str, str]) -> str:
    """Serialize bag-info.txt per RFC 8493 §2.2.2.

    Keys are Colon-Case. Values are single-line — the spec allows
    continuation lines, but every consumer we've tested handles
    single-line forms cleanly and the complication isn't worth it
    for the short strings we emit. Any CR/LF in a value is
    replaced with a space so a pasted multi-line name can't split
    the header into two fields.
    """
    lines: list[str] = []
    for key, value in info.items():
        flat = " ".join(str(value).split())
        lines.append(f"{key}: {flat}")
    return "\n".join(lines) + "\n"


# ASCII-only, filesystem-safe slug for the bag's top-level dir.
# Over-restrictive on purpose: some institutional ingesters barf on
# spaces, colons, and non-Latin characters in directory names.
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _slugify(name: str) -> str:
    scrubbed = _SLUG_RE.sub("_", name).strip("._-") or "project"
    return scrubbed[:64]


def build_bagit_zip(bundle: BagItBundle) -> bytes:
    """Serialize a :class:`BagItBundle` to a ZIP of a valid bag.

    Emits (in order, deterministic so re-exports diff cleanly):
    ``<slug>/bagit.txt``, ``<slug>/bag-info.txt``,
    ``<slug>/manifest-sha256.txt``, payload files under
    ``<slug>/data/``, then ``<slug>/tagmanifest-sha256.txt``.

    Deduplicates paths (a duplicate ``relative_path`` would produce
    two manifest lines for the same file and make validators
    reject the bag). Raises ``ValueError`` on duplicates because
    silent winner-take-all would lose archival data.
    """
    seen_paths: set[str] = set()
    for f in bundle.files:
        if f.relative_path in seen_paths:
            raise ValueError(f"duplicate payload path in bag: {f.relative_path}")
        seen_paths.add(f.relative_path)

    slug = _slugify(bundle.slug)
    # Stable order: sort by relative path so two runs with the same
    # inputs emit byte-identical ZIPs (easier to diff-review).
    ordered = sorted(bundle.files, key=lambda f: f.relative_path)

    # Payload manifest — one line per file: "<hash>  data/<path>".
    manifest_lines: list[str] = []
    total_bytes = 0
    for f in ordered:
        manifest_lines.append(f"{_sha256_hex(f.content)}  data/{f.relative_path}")
        total_bytes += len(f.content)
    manifest_body = "\n".join(manifest_lines) + "\n"

    # Enrich bag-info with fields the serializer is uniquely
    # positioned to compute (RFC 8493 §2.2.2). Payload-Oxum and
    # Bag-Size are derived from the payload bytes and can't be
    # authored by the caller without double-counting the work, so
    # the serializer owns them. Human metadata (Bagging-Date,
    # Source-Organization, External-Identifier, etc.) belongs to
    # the caller — we don't fill it in here, which avoids the
    # latent timezone-skew trap where the gather-layer date and a
    # serializer fallback date can disagree near midnight UTC.
    bag_info = dict(bundle.bag_info)
    bag_info.setdefault("Payload-Oxum", f"{total_bytes}.{len(ordered)}")
    bag_info.setdefault("Bag-Size", _human_size(total_bytes))
    bag_info_body = _render_bag_info(bag_info)

    # Tag manifest covers every non-payload text file. Consumer
    # validators check tag integrity independently of payload.
    tag_manifest_lines = [
        f"{_sha256_hex(_BAGIT_DECLARATION.encode('utf-8'))}  bagit.txt",
        f"{_sha256_hex(bag_info_body.encode('utf-8'))}  bag-info.txt",
        f"{_sha256_hex(manifest_body.encode('utf-8'))}  manifest-sha256.txt",
    ]
    tag_manifest_body = "\n".join(tag_manifest_lines) + "\n"

    buf = io.BytesIO()
    # Deterministic mtime for every archive member so two runs with
    # the same inputs produce identical ZIP bytes. Using the epoch
    # (1980-01-01 is the ZIP minimum but matching python-bagit
    # output used 2000-01-01 historically) — pick a constant.
    fixed_mtime = (2026, 4, 19, 12, 0, 0)
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:

        def _write(relpath: str, content: bytes) -> None:
            info = zipfile.ZipInfo(filename=f"{slug}/{relpath}", date_time=fixed_mtime)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o644 & 0xFFFF) << 16
            zf.writestr(info, content)

        _write("bagit.txt", _BAGIT_DECLARATION.encode("utf-8"))
        _write("bag-info.txt", bag_info_body.encode("utf-8"))
        _write("manifest-sha256.txt", manifest_body.encode("utf-8"))
        for f in ordered:
            _write(f"data/{f.relative_path}", f.content)
        _write("tagmanifest-sha256.txt", tag_manifest_body.encode("utf-8"))

    return buf.getvalue()


def _human_size(nbytes: int) -> str:
    # BagIt §2.2.2 suggests values like "1.2 GB" in Bag-Size. Keep
    # it short + approximate; consumers that need the exact byte
    # count read Payload-Oxum.
    units = (("GB", 1024**3), ("MB", 1024**2), ("kB", 1024), ("B", 1))
    for label, step in units:
        if nbytes >= step or label == "B":
            return f"{nbytes / step:.2f} {label}"
    return f"{nbytes} B"  # unreachable — included for type-checker


# ---------------------------------------------------------------------------
# Project → bundle
# ---------------------------------------------------------------------------


def _json_bytes(obj: object) -> bytes:
    """Serialize to deterministic UTF-8 JSON (sorted keys, 2-space
    indent). Sorted keys make diffs readable and make re-exports of
    the same project produce byte-identical payload files."""
    return json.dumps(obj, sort_keys=True, indent=2, default=str).encode("utf-8")


def gather_project_bag(session: Session, project_id: uuid.UUID) -> BagItBundle:
    """Read project state + produce a :class:`BagItBundle` ready
    for :func:`build_bagit_zip`.

    Raises :class:`LookupError` when the project is missing — the
    endpoint translates to 404.
    """
    project = session.get(Project, project_id)
    if project is None:
        raise LookupError(f"Project {project_id} not found")

    files: list[BagItFile] = []

    # data/project.json — top-level metadata + owner display name
    owner_display = _owner_display_name(session, project.owner_id)
    project_payload = {
        "id": str(project.id),
        "name": project.name,
        "description": project.description,
        "owner_display_name": owner_display,
        "created_at": project.created_at.astimezone(timezone.utc).isoformat()
        if project.created_at
        else None,
    }
    files.append(BagItFile("project.json", _json_bytes(project_payload)))

    # data/irb.json — validated IRB metadata if present. Same
    # degrade-on-drift rule as the DMP gather path.
    if project.irb_metadata is not None:
        try:
            irb = IrbMetadata.model_validate(project.irb_metadata)
            files.append(BagItFile("irb.json", _json_bytes(irb.model_dump(mode="json"))))
        except Exception:
            # Include the raw blob under a different name so the
            # archive still carries the operator's data (a stale
            # schema doesn't erase the record), annotated so a
            # consumer knows the validator rejected it.
            files.append(
                BagItFile(
                    "irb.invalid.json",
                    _json_bytes(
                        {
                            "_note": "IRB metadata failed schema validation",
                            "raw": project.irb_metadata,
                        }
                    ),
                )
            )

    # data/manifest.json — per-kind asset counts (non-archived)
    asset_counts = _count_assets(session, project_id)
    files.append(BagItFile("manifest.json", _json_bytes(asset_counts)))

    # data/publications/{id}.json — each PublishedDataset
    pub_stmt = (
        select(PublishedDataset)
        .where(col(PublishedDataset.project_id) == project_id)
        .where(col(PublishedDataset.archived_at).is_(None))
        .order_by(col(PublishedDataset.created_at).asc())
    )
    publications = session.scalars(pub_stmt).all()
    # Each publication's complete payload leaves Lodge in the bag, so every
    # one must be exportable in full; a bag never silently omits one.
    for row in publications:
        require_export(session, project_id, AssetKind.PUBLISHED_DATASET, row.id)
    for row in publications:
        files.append(
            BagItFile(
                f"publications/{row.id}.json",
                _json_bytes(
                    {
                        "id": str(row.id),
                        "label": row.label,
                        "description": row.description,
                        "source_type": row.source_type,
                        "source_name_at_publish": row.source_name_at_publish,
                        "visibility": row.visibility,
                        "schema_version": row.schema_version,
                        "created_at": row.created_at.astimezone(timezone.utc).isoformat()
                        if row.created_at
                        else None,
                        "citation_metadata": row.citation_metadata,
                        "payload": row.payload,
                    }
                ),
            )
        )

    # data/reports/{id}.{json,md}
    report_stmt = (
        select(Report)
        .where(col(Report.project_id) == project_id)
        .order_by(col(Report.created_at).asc())
    )
    for row in session.scalars(report_stmt).all():
        files.append(
            BagItFile(
                f"reports/{row.id}.json",
                _json_bytes(
                    {
                        "id": str(row.id),
                        "title": row.title,
                        "body_markdown": row.body_markdown,
                        "asset_refs": row.asset_refs,
                        "version": row.version,
                        "created_at": row.created_at.astimezone(timezone.utc).isoformat()
                        if row.created_at
                        else None,
                        "updated_at": row.updated_at.astimezone(timezone.utc).isoformat()
                        if row.updated_at
                        else None,
                    }
                ),
            )
        )
        files.append(
            BagItFile(
                f"reports/{row.id}.md",
                (row.body_markdown or "").encode("utf-8"),
            )
        )

    # data/dmp/{nsf,nih}.md — shared DMP gather; each renderer once
    dmp_ctx = gather_dmp_context(session, project_id)
    files.append(BagItFile("dmp/nsf.md", render_nsf_dmp_markdown(dmp_ctx).encode("utf-8")))
    files.append(BagItFile("dmp/nih.md", render_nih_dmsp_markdown(dmp_ctx).encode("utf-8")))

    bag_info = {
        "Source-Organization": "Lodge",
        "External-Identifier": str(project.id),
        "External-Description": (project.description or project.name)[:512],
        "Bagging-Date": datetime.now(timezone.utc).date().isoformat(),
    }

    return BagItBundle(
        slug=project.name,
        files=tuple(files),
        bag_info=bag_info,
    )


def _owner_display_name(session: Session, owner_id: Optional[uuid.UUID]) -> Optional[str]:
    """Same display-only rule as the DMP gather: never fall back
    to email. Bags travel outside the platform (deposit into
    institutional repositories, crawler ingestion); the email
    address belongs on the access-control side, not the archival
    artifact side."""
    if owner_id is None:
        return None
    owner = session.get(User, owner_id)
    if owner is None:
        return None
    display = (getattr(owner, "display_name", None) or "").strip()
    return display or None


def _count_assets(session: Session, project_id: uuid.UUID) -> dict[str, int]:
    from sqlmodel import func

    counts: dict[str, int] = defaultdict(int)
    for info in gallery_visible_kinds():
        if not info.is_project_scoped:
            continue
        model = model_for(info.kind)
        if not hasattr(model, "project_id"):
            continue
        stmt = select(func.count()).select_from(model).where(col(model.project_id) == project_id)
        if hasattr(model, "archived_at"):
            stmt = stmt.where(col(model.archived_at).is_(None))
        count = int(session.execute(stmt).scalar_one())
        if count:
            counts[info.display_plural] = count
    return dict(counts)


__all__ = [
    "BagItBundle",
    "BagItFile",
    "build_bagit_zip",
    "gather_project_bag",
]
