"""Seed the canonical cross-asset search benchmark project.

The seed is intentionally product-shaped: it creates a normal Lodge project
and exercises the same service or API handlers used by the application where
those paths are available in a host-native local environment.

Usage:
    python -m backend.scripts.seeds.seed_search_benchmark
    python -m backend.scripts.seeds.seed_search_benchmark --reset-project \
        --backup .tmp/search-benchmark/lodge-search-benchmark.dump
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

import pandas as pd
from sqlmodel import Session, col, create_engine, delete, select

from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.auth.local import hash_password
from backend.core.db.session import set_control_session_factory, set_session_factory
from backend.core.ingestion.tracker import compute_hash, record_processed
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.assets.glossary_terms import AssetGlossaryTerm
from backend.models.assets.tags import AssetTag
from backend.models.communications.conversations import Conversation
from backend.models.documents.documents import Document, DocumentChunk, document_parent_tenant_id
from backend.models.documents.reports import Report
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.operations.quality_runs import QualityRun
from backend.models.publishing import PublishedDataset
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.models.tables.data_tables import DataTable
from backend.models.transforms.storage import Transform
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.assets import AssetKind
from backend.modules.glossary.assignments import attach_term
from backend.modules.glossary.service import create_term
from backend.modules.lineage import record_edge
from backend.modules.ontology.projection.contract import (
    PROJECTION_RUN_STATUS_COMPLETED,
    ProjectionEnvelope,
    start_projection_run,
)
from backend.modules.quality.rules import create_rule
from backend.modules.quality.runs import record_quality_run
from backend.modules.versions import snapshot_document

PROJECT_NAME = "Lodge Search Benchmark: Northstar Retail"
PROJECT_DESCRIPTION = (
    "Canonical local benchmark project for evaluating graph-augmented search "
    "across Lodge documents, tables, workspaces, transforms, ontology rows, "
    "tags, glossary assignments, quality signals, and lineage edges."
)
ADMIN_EMAIL = "admin@lodge.local"
ADMIN_PASSWORD = "admin"
ADMIN_DISPLAY_NAME = "Admin"
DEFAULT_OUTPUT_DIR = Path(".tmp/search-benchmark")
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SeededAsset:
    """One addressable benchmark asset written to the manifest."""

    kind: str
    id: str
    label: str
    creation_path: str


@dataclass(frozen=True)
class FixtureGap:
    """A truthful record of where local seeding cannot hit the full product path."""

    area: str
    reason: str
    mitigation: str


def stable_dataframe_hash(df: pd.DataFrame) -> str:
    """Content hash for idempotent DataTable materialization."""

    csv_bytes = df.to_csv(index=False, lineterminator="\n").encode("utf-8")
    return hashlib.sha256(csv_bytes).hexdigest()


def build_search_benchmark_judgments() -> list[dict[str, Any]]:
    """Return symbolic benchmark judgments for the Northstar project."""

    return [
        {
            "id": "q_weekly_sales_policy",
            "query": "How should weekly sales treat outlet stores and new stores?",
            "context": {"user_role": "analyst"},
            "relevant": [
                {
                    "kind": AssetKind.DOCUMENT.value,
                    "asset_ref": "document/retail_metrics_operating_notes",
                    "locator": {"chunk_ref": "weekly-sales-policy"},
                    "grade": 3,
                },
                {
                    "kind": AssetKind.DATATABLE.value,
                    "asset_ref": "datatable/retail_orders_fact",
                    "locator": {"column": "net_sales"},
                    "grade": 2,
                },
                {
                    "kind": AssetKind.DOCUMENT_WORKSPACE.value,
                    "asset_ref": "document_workspace/weekly_sales_definition_draft",
                    # The draft's only real markdown section; a "policy"
                    # section does not exist in the artifact.
                    "locator": {"section": "Weekly Sales Definition"},
                    "grade": 2,
                },
            ],
            "must_not_return": [
                {
                    "kind": AssetKind.DOCUMENT.value,
                    "asset_ref": "document/archived_weekly_sales_notes",
                    "reason": "archived superseded policy",
                }
            ],
        },
        {
            "id": "q_retention_score_source",
            "query": "Which transform produces the retention risk score?",
            "context": {"user_role": "analyst"},
            "relevant": [
                {
                    "kind": AssetKind.TRANSFORM.value,
                    "asset_ref": "transform/retention_risk_score_sql",
                    "locator": {"line_range": [1, 12]},
                    "grade": 3,
                },
                {
                    "kind": AssetKind.DATATABLE.value,
                    "asset_ref": "datatable/retention_scores",
                    "locator": {"column": "retention_risk_score"},
                    "grade": 2,
                },
                {
                    "kind": AssetKind.DOCUMENT.value,
                    "asset_ref": "document/retention_model_card",
                    "locator": {"chunk_ref": "risk-score-definition"},
                    "grade": 2,
                },
            ],
        },
        {
            "id": "q_outlet_network",
            "query": "Where is the graph view connecting outlet stores to retention risk?",
            "context": {"user_role": "builder"},
            "relevant": [
                {
                    "kind": AssetKind.NETWORK_WORKSPACE.value,
                    "asset_ref": "network_workspace/outlet_retention_network",
                    "locator": {"view": "mapping"},
                    "grade": 3,
                },
                {
                    "kind": AssetKind.NETWORK_MAPPING.value,
                    "asset_ref": "network_mapping/store_channel_mapping",
                    "locator": {"field": "edge_weight_col"},
                    "grade": 2,
                },
                {
                    "kind": AssetKind.ENTITY.value,
                    "asset_ref": "entity/outlet_channel",
                    "locator": {"property": "definition"},
                    "grade": 2,
                },
            ],
        },
        {
            "id": "q_customer_c004_risk",
            "query": "Find evidence explaining why customer C-004 is high risk.",
            "context": {"user_role": "analyst"},
            "relevant": [
                {
                    "kind": AssetKind.DATATABLE.value,
                    "asset_ref": "datatable/retention_scores",
                    "locator": {"row": {"customer_id": "C-004"}},
                    "grade": 3,
                },
                {
                    "kind": AssetKind.ENTITY.value,
                    "asset_ref": "entity/customer_c004",
                    "locator": {"property": "risk_notes"},
                    "grade": 2,
                },
                {
                    "kind": AssetKind.DOCUMENT.value,
                    "asset_ref": "document/support_transcript_c004",
                    "locator": {"chunk_ref": "refund-complaint"},
                    "grade": 2,
                },
            ],
        },
        {
            "id": "q_sales_dashboard",
            "query": "Which workspace summarizes sales, returns, and outlet mix?",
            "context": {"user_role": "analyst"},
            "relevant": [
                {
                    "kind": AssetKind.SPREADSHEET_WORKSPACE.value,
                    "asset_ref": "spreadsheet_workspace/weekly_sales_review",
                    "locator": {"sheet": "Retail Orders Fact"},
                    "grade": 3,
                },
            ],
        },
        {
            "id": "q_citable_weekly_sales_artifact",
            "query": "What frozen artifact should be cited for the weekly sales definition?",
            "context": {"user_role": "research"},
            "relevant": [
                {
                    "kind": AssetKind.PUBLISHED_DATASET.value,
                    "asset_ref": "published_dataset/weekly_sales_policy_snapshot",
                    "locator": {"payload": "document_workspace"},
                    "grade": 3,
                },
                {
                    "kind": "report",
                    "asset_ref": "report/search_benchmark_readme",
                    "locator": {"section": "Definition audit"},
                    "grade": 1,
                },
            ],
        },
    ]


def resolve_judgments(
    judgments: Iterable[Mapping[str, Any]],
    assets: Mapping[str, SeededAsset],
) -> list[dict[str, Any]]:
    """Attach concrete UUIDs to every symbolic asset_ref in judgments."""

    resolved: list[dict[str, Any]] = []
    for judgment in judgments:
        item = dict(judgment)
        item["relevant"] = [
            _resolve_judgment_entry(entry, assets)
            for entry in judgment.get("relevant", [])
            if isinstance(entry, Mapping)
        ]
        item["must_not_return"] = [
            _resolve_judgment_entry(entry, assets)
            for entry in judgment.get("must_not_return", [])
            if isinstance(entry, Mapping)
        ]
        resolved.append(item)
    return resolved


def _resolve_judgment_entry(
    entry: Mapping[str, Any],
    assets: Mapping[str, SeededAsset],
) -> dict[str, Any]:
    out = dict(entry)
    asset_ref = str(out.get("asset_ref") or "")
    if not asset_ref:
        raise ValueError("judgment entry missing asset_ref")
    asset = assets.get(asset_ref)
    if asset is None:
        raise KeyError(f"judgment references unseeded asset_ref {asset_ref!r}")
    out["asset_id"] = asset.id
    return out


class SearchBenchmarkSeeder:
    """Create a production-shaped Lodge project for search evaluation."""

    def __init__(self, *, engine) -> None:
        self.engine = engine
        self.assets: dict[str, SeededAsset] = {}
        self.fixture_gaps: list[FixtureGap] = []

    def session(self) -> Session:
        return Session(self.engine)

    def seed(self, *, reset_project: bool = False) -> dict[str, Any]:
        admin = self.ensure_admin_user()
        auth_user = AuthUser(
            user_id=str(admin.id),
            email=admin.email,
            display_name=admin.display_name,
            is_admin=admin.is_admin,
            tenant_id=admin.tenant_id,
        )
        project = self.ensure_project(auth_user, reset_project=reset_project)

        datatables = self.ensure_datatables(project.id)
        documents = self.ensure_documents(project.id)
        self.ensure_entities(project.id, datatables=datatables, documents=documents)
        network_mapping = self.ensure_network_mapping(auth_user, project.id, datatables)
        transform = self.ensure_transform(auth_user, project.id, datatables)

        document_workspace = self.ensure_document_workspace(
            auth_user,
            project.id,
            documents["retail_metrics_operating_notes"],
        )
        self.ensure_spreadsheet_workspace(
            auth_user,
            project.id,
            datatables["retail_orders_fact"],
        )
        network_workspace = self.ensure_network_workspace(
            auth_user,
            project.id,
            network_mapping,
        )
        published = self.ensure_publication(auth_user, project.id, document_workspace)
        conversation = self.ensure_conversation(auth_user, project.id, document_workspace)
        report = self.ensure_report(
            auth_user,
            project.id,
            datatables=datatables,
            documents=documents,
            transform=transform,
            published=published,
        )

        self.ensure_tags(
            auth_user,
            project.id,
            [
                (
                    AssetKind.DOCUMENT,
                    documents["retail_metrics_operating_notes"].id,
                    "definition",
                    "#2563eb",
                ),
                (AssetKind.DATATABLE, datatables["retail_orders_fact"].id, "sales", "#16a34a"),
                (AssetKind.TRANSFORM, transform.id, "derived", "#9333ea"),
                (AssetKind.NETWORK_WORKSPACE, network_workspace.id, "graph", "#0f766e"),
                (AssetKind.PUBLISHED_DATASET, published.id, "canonical", "#111827"),
            ],
        )
        self.ensure_pins(
            auth_user,
            project.id,
            [
                (AssetKind.DOCUMENT, documents["retail_metrics_operating_notes"].id),
                (AssetKind.TRANSFORM, transform.id),
                (AssetKind.PUBLISHED_DATASET, published.id),
            ],
        )
        self.ensure_social_signals(
            auth_user,
            [
                (
                    AssetKind.DOCUMENT,
                    documents["retail_metrics_operating_notes"].id,
                    "Policy source for weekly sales questions.",
                ),
                (
                    AssetKind.DATATABLE,
                    datatables["retail_orders_fact"].id,
                    "Bookmark for baseline table search coverage.",
                ),
                (
                    AssetKind.PUBLISHED_DATASET,
                    published.id,
                    "Canonical frozen citation target.",
                ),
            ],
        )
        self.ensure_glossary(project.id, admin.id, datatables, documents, transform)
        self.ensure_quality_signals(admin.id, datatables["retail_orders_fact"])

        self.add_asset(
            "report/search_benchmark_readme",
            "report",
            report.id,
            report.title,
            "backend.api.reports.create_project_report",
        )
        self.add_asset(
            "conversation/search_benchmark_live_agent",
            AssetKind.CONVERSATION.value,
            conversation.id,
            conversation.title or "Search benchmark live-agent run",
            "backend.api.research.create_conversation",
        )

        judgments = build_search_benchmark_judgments()
        return {
            "schema_version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "project": {
                "id": str(project.id),
                "name": project.name,
                "description": project.description,
            },
            "owner": {
                "id": str(admin.id),
                "email": admin.email,
                "display_name": admin.display_name,
            },
            "assets": {key: asdict(value) for key, value in sorted(self.assets.items())},
            "judgments": judgments,
            "resolved_judgments": resolve_judgments(judgments, self.assets),
            "fixture_gaps": [asdict(gap) for gap in self.fixture_gaps],
        }

    def ensure_admin_user(self) -> User:
        with self.session() as session:
            existing = session.exec(select(User).where(User.email == ADMIN_EMAIL)).first()
            if existing is not None:
                if not existing.is_active or not existing.is_admin:
                    existing.is_active = True
                    existing.is_admin = True
                    session.add(existing)
                    session.commit()
                    session.refresh(existing)
                return existing
            admin = User(
                email=ADMIN_EMAIL,
                display_name=ADMIN_DISPLAY_NAME,
                hashed_password=hash_password(ADMIN_PASSWORD),
                auth_provider="local",
                is_active=True,
                is_admin=True,
            )
            session.add(admin)
            session.commit()
            session.refresh(admin)
            return admin

    def ensure_project(self, user: AuthUser, *, reset_project: bool) -> Any:
        from backend.models.access.users import User as DbUser
        from backend.models.projects.projects import Project

        with self.session() as session:
            existing = session.exec(select(Project).where(Project.name == PROJECT_NAME)).first()
            if existing is not None and reset_project:
                session.delete(existing)
                session.commit()
                existing = None
            if existing is not None:
                return existing
            # Created directly rather than through the API route handler:
            # the handler resolves tenant via a FastAPI dependency that
            # only exists in request context.
            owner = session.get(DbUser, uuid.UUID(str(user.user_id)))
            project = Project(
                name=PROJECT_NAME,
                description=PROJECT_DESCRIPTION,
                owner_id=owner.id if owner is not None else uuid.UUID(str(user.user_id)),
                tenant_id=owner.tenant_id if owner is not None else None,
            )
            session.add(project)
            session.commit()
            session.refresh(project)
            return project

    def ensure_datatables(self, project_id: uuid.UUID) -> dict[str, DataTable]:
        specs = {
            "retail_orders_fact": (
                "Retail Orders Fact",
                pd.DataFrame(
                    [
                        {
                            "order_id": "O-1001",
                            "store_id": "S-001",
                            "sold_at": "2026-05-18",
                            "channel": "web",
                            "gross_sales": 145.20,
                            "net_sales": 132.10,
                            "is_returned": False,
                            "is_outlet": False,
                            "is_new_store": False,
                            "customer_id": "C-001",
                        },
                        {
                            "order_id": "O-1002",
                            "store_id": "S-002",
                            "sold_at": "2026-05-19",
                            "channel": "store",
                            "gross_sales": 210.00,
                            "net_sales": 210.00,
                            "is_returned": False,
                            "is_outlet": True,
                            "is_new_store": False,
                            "customer_id": "C-004",
                        },
                        {
                            "order_id": "O-1003",
                            "store_id": "S-003",
                            "sold_at": "2026-05-20",
                            "channel": "marketplace",
                            "gross_sales": 84.00,
                            "net_sales": 0.00,
                            "is_returned": True,
                            "is_outlet": False,
                            "is_new_store": True,
                            "customer_id": "C-004",
                        },
                        {
                            "order_id": "O-1004",
                            "store_id": "S-001",
                            "sold_at": "2026-05-21",
                            "channel": "store",
                            "gross_sales": 310.50,
                            "net_sales": 301.25,
                            "is_returned": False,
                            "is_outlet": False,
                            "is_new_store": False,
                            "customer_id": "C-007",
                        },
                    ]
                ),
                "retail_orders_fact.csv",
            ),
            "retail_stores": (
                "Retail Stores",
                pd.DataFrame(
                    [
                        {
                            "store_id": "S-001",
                            "store_name": "North Loop",
                            "region": "Midwest",
                            "channel": "core",
                            "weekly_sales": 433.35,
                            "longitude": -93.2699,
                            "latitude": 44.9867,
                        },
                        {
                            "store_id": "S-002",
                            "store_name": "River Outlet",
                            "region": "Midwest",
                            "channel": "outlet",
                            "weekly_sales": 210.00,
                            "longitude": -93.2150,
                            "latitude": 44.9802,
                        },
                        {
                            "store_id": "S-003",
                            "store_name": "Market Launch",
                            "region": "Online",
                            "channel": "new_store",
                            "weekly_sales": 84.00,
                            "longitude": -93.3004,
                            "latitude": 44.9701,
                        },
                    ]
                ),
                "retail_stores.csv",
            ),
            "store_channel_edges": (
                "Store Channel Edges",
                pd.DataFrame(
                    [
                        {
                            "source_store_id": "S-001",
                            "target_store_id": "S-002",
                            "relationship": "inventory_transfer",
                            "transfer_weight": 0.67,
                        },
                        {
                            "source_store_id": "S-002",
                            "target_store_id": "S-003",
                            "relationship": "customer_overlap",
                            "transfer_weight": 0.42,
                        },
                    ]
                ),
                "store_channel_edges.csv",
            ),
            "retention_scores": (
                "Retention Scores",
                pd.DataFrame(
                    [
                        {
                            "customer_id": "C-001",
                            "last_order_id": "O-1001",
                            "return_rate_90d": 0.00,
                            "outlet_order_count": 0,
                            "retention_risk_score": 0.21,
                            "risk_band": "low",
                        },
                        {
                            "customer_id": "C-004",
                            "last_order_id": "O-1003",
                            "return_rate_90d": 0.50,
                            "outlet_order_count": 1,
                            "retention_risk_score": 0.87,
                            "risk_band": "high",
                        },
                        {
                            "customer_id": "C-007",
                            "last_order_id": "O-1004",
                            "return_rate_90d": 0.00,
                            "outlet_order_count": 0,
                            "retention_risk_score": 0.18,
                            "risk_band": "low",
                        },
                    ]
                ),
                "retention_scores.csv",
            ),
        }
        out: dict[str, DataTable] = {}
        for slug, (display_name, df, filename) in specs.items():
            with self.session() as session:
                content_hash = stable_dataframe_hash(df)
                existing = session.exec(
                    select(DataTable)
                    .where(DataTable.project_id == project_id)
                    .where(DataTable.content_hash == content_hash)
                    .where(col(DataTable.archived_at).is_(None))
                ).first()
                table = existing or create_table_from_dataframe(
                    session,
                    project_id=project_id,
                    display_name=display_name,
                    df=df,
                    source_filename=filename,
                    content_hash=content_hash,
                )
                out[slug] = table
                self.add_asset(
                    f"datatable/{slug}",
                    AssetKind.DATATABLE.value,
                    table.id,
                    table.display_name,
                    "backend.core.tables.ingest.create_table_from_dataframe",
                )
        return out

    def ensure_documents(self, project_id: uuid.UUID) -> dict[str, Document]:
        specs: dict[str, dict[str, Any]] = {
            "retail_metrics_operating_notes": {
                "title": "Retail Metrics Operating Notes",
                "source_path": "benchmark/docs/retail_metrics_operating_notes.md",
                "chunks": [
                    (
                        "weekly-sales-policy",
                        "Weekly sales uses net_sales for completed orders in the reporting week. "
                        "Outlet stores are excluded from comparable sales unless the requester "
                        "asks for total enterprise sales. New stores opened in the last 13 weeks "
                        "are excluded from comp sales but included in total sales.",
                    ),
                    (
                        "channel-policy",
                        "Sales channel filters are explicit: web, store, marketplace, and outlet. "
                        "Returned orders should use net_sales after refunds, not gross_sales.",
                    ),
                ],
                "archived": False,
            },
            "retention_model_card": {
                "title": "Retention Risk Model Card",
                "source_path": "benchmark/docs/retention_model_card.md",
                "chunks": [
                    (
                        "risk-score-definition",
                        "The retention_risk_score combines recent returns, outlet-heavy ordering, "
                        "and support sentiment. Scores above 0.80 are high risk and should be "
                        "reviewed with the latest support transcript.",
                    ),
                    (
                        "model-limitations",
                        "The model is directional evidence, not an automated decision. Analysts "
                        "must cite the score table and at least one supporting document.",
                    ),
                ],
                "archived": False,
            },
            "support_transcript_c004": {
                "title": "Support Transcript C-004",
                "source_path": "benchmark/docs/support_transcript_c004.txt",
                "chunks": [
                    (
                        "refund-complaint",
                        "Customer C-004 contacted support after an outlet order and a marketplace "
                        "return in the same week. The customer complained that the refund delay "
                        "made them unlikely to buy again.",
                    ),
                ],
                "archived": False,
            },
            "archived_weekly_sales_notes": {
                "title": "Archived Weekly Sales Notes",
                "source_path": "benchmark/docs/archived_weekly_sales_notes.md",
                "chunks": [
                    (
                        "superseded-policy",
                        "Superseded note: weekly sales previously used gross_sales and included "
                        "outlet stores in all weekly totals. This policy is archived and should "
                        "not be returned as current guidance.",
                    ),
                ],
                "archived": True,
            },
        }
        out: dict[str, Document] = {}
        for slug, spec in specs.items():
            text = "\n\n".join(chunk_text for _, chunk_text in spec["chunks"])
            content_hash = compute_hash(text.encode("utf-8"))
            with self.session() as session:
                doc = record_processed(
                    session,
                    source_path=str(spec["source_path"]),
                    title=str(spec["title"]),
                    mime_type="text/markdown",
                    project_id=project_id,
                    content_hash=content_hash,
                    chunk_count=len(spec["chunks"]),
                    processing_status="complete",
                    extra_metadata={
                        "benchmark": "graph-augmented-asset-retrieval",
                        "canonical_ref": f"document/{slug}",
                    },
                    snapshot_on_complete=False,
                )
            with self.session() as session:
                stored = session.get(Document, doc.id)
                if stored is None:
                    raise RuntimeError(f"document {slug} disappeared during seed")
                doc = stored
                session.exec(delete(DocumentChunk).where(col(DocumentChunk.document_id) == doc.id))
                tenant_id = document_parent_tenant_id(session, doc)
                for index, (chunk_ref, chunk_text) in enumerate(spec["chunks"]):
                    session.add(
                        DocumentChunk(
                            document_id=doc.id,
                            chunk_index=index,
                            content=chunk_text,
                            token_count=len(chunk_text.split()),
                            metadata_json={
                                "chunk_ref": chunk_ref,
                                "canonical_ref": f"document/{slug}",
                            },
                            tenant_id=tenant_id,
                        )
                    )
                if spec["archived"]:
                    doc.archived_at = datetime.now(timezone.utc)
                session.add(doc)
                try:
                    snapshot_document(session, doc.id, label="benchmark seed")
                except Exception:
                    logger.exception("failed to snapshot benchmark document %s", doc.id)
                session.commit()
                session.refresh(doc)
                out[slug] = doc
                self.add_asset(
                    f"document/{slug}",
                    AssetKind.DOCUMENT.value,
                    doc.id,
                    doc.title,
                    "backend.core.ingestion.tracker.record_processed+DocumentChunk",
                )
        return out

    def ensure_entities(
        self,
        project_id: uuid.UUID,
        *,
        datatables: Mapping[str, DataTable],
        documents: Mapping[str, Document],
    ) -> dict[str, Entity]:
        from backend.models.knowledge.ontology_projections import OntologyProjectionRun

        _ = OntologyProjectionRun
        specs: dict[str, dict[str, Any]] = {
            "outlet_channel": {
                "entity_type": "business_concept",
                "canonical_name": "Outlet Channel",
                "aliases": ["outlet stores", "clearance channel"],
                "properties": {
                    "definition": "Outlet stores are excluded from comparable sales by default.",
                    "benchmark_ref": "entity/outlet_channel",
                },
                "context_summary": "Policy concept from the retail metrics operating notes.",
                "source_kind": AssetKind.DOCUMENT,
                "source_id": documents["retail_metrics_operating_notes"].id,
            },
            "retention_risk_score": {
                "entity_type": "metric",
                "canonical_name": "Retention Risk Score",
                "aliases": ["retention_risk_score", "risk score"],
                "properties": {
                    "definition": "A customer-level risk score produced by the SQL transform.",
                    "column": "retention_risk_score",
                    "benchmark_ref": "entity/retention_risk_score",
                },
                "context_summary": "Metric in the retention score output table.",
                "source_kind": AssetKind.DATATABLE,
                "source_id": datatables["retention_scores"].id,
            },
            "customer_c004": {
                "entity_type": "customer",
                "canonical_name": "Customer C-004",
                "aliases": ["C-004"],
                "properties": {
                    "risk_notes": (
                        "High risk because of an outlet order, a return, and a support complaint."
                    ),
                    "benchmark_ref": "entity/customer_c004",
                },
                "context_summary": (
                    "Customer with a high retention_risk_score and support evidence."
                ),
                "source_kind": AssetKind.DOCUMENT,
                "source_id": documents["support_transcript_c004"].id,
            },
        }
        out: dict[str, Entity] = {}
        with self.session() as session:
            for slug, spec in specs.items():
                entity = session.exec(
                    select(Entity)
                    .where(Entity.project_id == project_id)
                    .where(Entity.entity_type == spec["entity_type"])
                    .where(Entity.canonical_name == spec["canonical_name"])
                ).first()
                if entity is None:
                    _projection_run, projection_envelope = self._benchmark_projection_envelope(
                        session,
                        project_id=project_id,
                        source_kind=spec["source_kind"],
                        source_id=spec["source_id"],
                        write_scope=f"search-benchmark:entity:{slug}",
                    )
                    entity = create_entity(
                        session,
                        project_id,
                        str(spec["entity_type"]),
                        str(spec["canonical_name"]),
                        properties=dict(spec["properties"]),
                        context=str(spec["context_summary"]),
                        projection_envelope=projection_envelope,
                    )
                    entity.aliases = list(spec["aliases"])
                    session.add(entity)
                out[slug] = entity
                self.add_asset(
                    f"entity/{slug}",
                    AssetKind.ENTITY.value,
                    entity.id,
                    entity.canonical_name,
                    "fixture_model_insert+backend.modules.lineage.record_edge",
                )
                record_edge(
                    session,
                    upstream_kind=spec["source_kind"],
                    upstream_id=spec["source_id"],
                    downstream_kind=AssetKind.ENTITY,
                    downstream_id=entity.id,
                    edge_type="produces",
                    edge_metadata={"benchmark_ref": f"entity/{slug}"},
                    tenant_id=entity.tenant_id,
                    emitter=EmitterEnvelope(
                        emitter_kind=EMITTER_KIND_SYSTEM,
                        tool_name="seed_search_benchmark",
                    ),
                )
            self._ensure_relationship(
                session,
                project_id=project_id,
                source=out["customer_c004"],
                target=out["retention_risk_score"],
                relationship_type="has_metric",
            )
            self._ensure_relationship(
                session,
                project_id=project_id,
                source=out["retention_risk_score"],
                target=out["outlet_channel"],
                relationship_type="uses_signal",
            )
            session.commit()
        return out

    def _benchmark_projection_envelope(
        self,
        session: Session,
        *,
        project_id: uuid.UUID,
        source_kind: AssetKind,
        source_id: uuid.UUID,
        write_scope: str,
    ) -> tuple[object, ProjectionEnvelope]:
        projection_run, projection_envelope = start_projection_run(
            session,
            project_id=project_id,
            tenant_id=None,
            source_asset_kind=source_kind,
            source_asset_id=source_id,
            projector_id="search_benchmark_seed",
            write_scope=write_scope,
            metadata={"benchmark": PROJECT_NAME},
        )
        projection_run.status = PROJECTION_RUN_STATUS_COMPLETED
        projection_run.completed_at = datetime.now(timezone.utc)
        session.add(projection_run)
        return projection_run, projection_envelope

    def _ensure_relationship(
        self,
        session: Session,
        *,
        project_id: uuid.UUID,
        source: Entity,
        target: Entity,
        relationship_type: str,
    ) -> EntityRelationship:
        relationship = session.exec(
            select(EntityRelationship)
            .where(EntityRelationship.project_id == project_id)
            .where(EntityRelationship.from_entity_id == source.id)
            .where(EntityRelationship.to_entity_id == target.id)
            .where(EntityRelationship.relationship_type == relationship_type)
        ).first()
        if relationship is not None:
            return relationship
        _projection_run, projection_envelope = self._benchmark_projection_envelope(
            session,
            project_id=project_id,
            source_kind=AssetKind.ENTITY,
            source_id=source.id,
            write_scope=f"search-benchmark:relationship:{source.id}:{target.id}:{relationship_type}",
        )
        relationship = create_relationship(
            session,
            project_id,
            source.id,
            target.id,
            relationship_type,
            properties={"benchmark": True},
            projection_envelope=projection_envelope,
        )
        return relationship

    def ensure_network_mapping(
        self,
        user: AuthUser,
        project_id: uuid.UUID,
        datatables: Mapping[str, DataTable],
    ) -> NetworkMapping:
        from backend.api.network.mapping import create_mapping
        from backend.models.workspaces.network_mappings import (
            NetworkFilterSpec,
            NetworkMappingCreate,
        )

        with self.session() as session:
            existing = session.exec(
                select(NetworkMapping)
                .where(NetworkMapping.project_id == project_id)
                .where(NetworkMapping.display_name == "Store Channel Mapping")
            ).first()
            if existing is not None:
                mapping = existing
            else:
                create_mapping(
                    NetworkMappingCreate(
                        project_id=project_id,
                        display_name="Store Channel Mapping",
                        node_table_id=datatables["retail_stores"].id,
                        edge_table_id=datatables["store_channel_edges"].id,
                        node_id_col="store_id",
                        node_label_col="store_name",
                        edge_source_col="source_store_id",
                        edge_target_col="target_store_id",
                        edge_weight_col="transfer_weight",
                        color_by_col="channel",
                        size_by_col="weekly_sales",
                        filters=[
                            NetworkFilterSpec(
                                col="channel",
                                type="multi",
                                display_name="Channel",
                            )
                        ],
                    ),
                    user=user,
                )
                mapping = session.exec(
                    select(NetworkMapping)
                    .where(NetworkMapping.project_id == project_id)
                    .where(NetworkMapping.display_name == "Store Channel Mapping")
                ).one()
        self.add_asset(
            "network_mapping/store_channel_mapping",
            AssetKind.NETWORK_MAPPING.value,
            mapping.id,
            mapping.display_name,
            "backend.api.network_mapping.create_mapping",
        )
        return mapping

    def ensure_transform(
        self,
        user: AuthUser,
        project_id: uuid.UUID,
        datatables: Mapping[str, DataTable],
    ) -> Transform:
        from backend.api.transforms import create_transform
        from backend.core.transforms.lineage import emit_transform_lineage
        from backend.models.assets.edges import AssetEdge
        from backend.models.pipelines.pipeline_runs import PipelineRun
        from backend.models.transforms.schemas import TransformCreate
        from backend.models.transforms.storage import TransformKind

        _ = PipelineRun
        source_code = """select
  customer_id,
  max(order_id) as last_order_id,
  avg(case when is_returned then 1.0 else 0.0 end) as return_rate_90d,
  sum(case when is_outlet then 1 else 0 end) as outlet_order_count,
  least(
    0.95,
    avg(case when is_returned then 0.45 else 0.05 end)
      + sum(case when is_outlet then 0.20 else 0.0 end)
  ) as retention_risk_score
from retail_orders_fact
group by customer_id;"""
        with self.session() as session:
            transform = session.exec(
                select(Transform)
                .where(Transform.project_id == project_id)
                .where(Transform.display_name == "Retention Risk Score SQL")
            ).first()
        if transform is None:
            create_transform(
                TransformCreate(
                    project_id=project_id,
                    display_name="Retention Risk Score SQL",
                    description="Benchmark transform that materializes customer retention risk.",
                    kind=TransformKind.SQL.value,
                    source_code=source_code,
                    inputs=[
                        {
                            "kind": AssetKind.DATATABLE.value,
                            "id": str(datatables["retail_orders_fact"].id),
                        }
                    ],
                ),
                user=user,
            )
        with self.session() as session:
            transform = session.exec(
                select(Transform)
                .where(Transform.project_id == project_id)
                .where(Transform.display_name == "Retention Risk Score SQL")
            ).one()
            changed = (
                transform.output_asset_kind != AssetKind.DATATABLE.value
                or transform.output_asset_id != datatables["retention_scores"].id
            )
            transform.output_asset_kind = AssetKind.DATATABLE.value
            transform.output_asset_id = datatables["retention_scores"].id
            transform.last_run_at = datetime.now(timezone.utc)
            session.add(transform)
            has_output_edge = session.exec(
                select(AssetEdge)
                .where(AssetEdge.upstream_kind == AssetKind.TRANSFORM.value)
                .where(AssetEdge.upstream_id == transform.id)
                .where(AssetEdge.downstream_kind == AssetKind.DATATABLE.value)
                .where(AssetEdge.downstream_id == datatables["retention_scores"].id)
                .where(AssetEdge.edge_type == "produces")
            ).first()
            if changed or has_output_edge is None:
                emit_transform_lineage(
                    session,
                    transform,
                    output_asset_kind=AssetKind.DATATABLE.value,
                    output_asset_id=datatables["retention_scores"].id,
                    row_count=datatables["retention_scores"].row_count,
                    materialization_context={"benchmark": "search"},
                )
            session.commit()
            session.refresh(transform)
        self.add_asset(
            "transform/retention_risk_score_sql",
            AssetKind.TRANSFORM.value,
            transform.id,
            transform.display_name,
            "backend.api.transforms.create_transform+backend.core.transforms.lineage.emit_transform_lineage",
        )
        return transform

    def ensure_document_workspace(
        self,
        user: AuthUser,
        project_id: uuid.UUID,
        source_doc: Document,
    ) -> DocumentWorkspace:
        from backend.api.document_workspaces.helpers import _add_source_workspace

        with self.session() as session:
            existing = session.exec(
                select(DocumentWorkspace)
                .where(DocumentWorkspace.project_id == project_id)
                .where(DocumentWorkspace.name == "Weekly Sales Definition Draft")
            ).first()
            if existing is None:
                source = session.get(Document, source_doc.id)
                if source is None:
                    raise RuntimeError("seed source document disappeared")
                _add_source_workspace(
                    session,
                    project_id=project_id,
                    source_doc=source,
                    actor_id=uuid.UUID(str(user.user_id)),
                    name="Weekly Sales Definition Draft",
                    content_format="docx",
                    materialized_text=(
                        "# Weekly Sales Definition\n\n"
                        "Use net_sales for completed orders. Outlet stores and new stores "
                        "are explicit policy choices and should be cited in answers."
                    ),
                )
                session.commit()
                existing = session.exec(
                    select(DocumentWorkspace)
                    .where(DocumentWorkspace.project_id == project_id)
                    .where(DocumentWorkspace.name == "Weekly Sales Definition Draft")
                ).one()
        self.add_asset(
            "document_workspace/weekly_sales_definition_draft",
            AssetKind.DOCUMENT_WORKSPACE.value,
            existing.id,
            existing.name,
            "backend.api.document_workspaces.create_document_workspace",
        )
        return existing

    def ensure_spreadsheet_workspace(
        self,
        user: AuthUser,
        project_id: uuid.UUID,
        source_table: DataTable,
    ) -> Any:
        from backend.api.spreadsheet_workspace.crud.create import create_spreadsheet_workspace
        from backend.models.tables.spreadsheets import (
            SpreadsheetWorkspace,
            SpreadsheetWorkspaceCreate,
        )

        with self.session() as session:
            existing = session.exec(
                select(SpreadsheetWorkspace)
                .where(SpreadsheetWorkspace.project_id == project_id)
                .where(SpreadsheetWorkspace.name == "Weekly Sales Review")
            ).first()
            if existing is None:
                create_spreadsheet_workspace(
                    SpreadsheetWorkspaceCreate(
                        project_id=project_id,
                        name="Weekly Sales Review",
                        description="Spreadsheet seeded from the retail orders fact table.",
                        data_source_kind="datatable",
                        data_source_id=source_table.id,
                    ),
                    user=user,
                )
                existing = session.exec(
                    select(SpreadsheetWorkspace)
                    .where(SpreadsheetWorkspace.project_id == project_id)
                    .where(SpreadsheetWorkspace.name == "Weekly Sales Review")
                ).one()
        self.add_asset(
            "spreadsheet_workspace/weekly_sales_review",
            AssetKind.SPREADSHEET_WORKSPACE.value,
            existing.id,
            existing.name,
            "backend.api.spreadsheet_workspace.create_spreadsheet_workspace",
        )
        return existing

    def ensure_network_workspace(
        self,
        user: AuthUser,
        project_id: uuid.UUID,
        mapping: NetworkMapping,
    ) -> Any:
        from backend.api.network.workspaces import create_network_workspace
        from backend.models.workspaces.network import NetworkWorkspace, NetworkWorkspaceCreate

        with self.session() as session:
            existing = session.exec(
                select(NetworkWorkspace)
                .where(NetworkWorkspace.project_id == project_id)
                .where(NetworkWorkspace.name == "Outlet Retention Network")
            ).first()
            if existing is None:
                create_network_workspace(
                    NetworkWorkspaceCreate(
                        project_id=project_id,
                        name="Outlet Retention Network",
                        description=(
                            "Network view over stores, channel overlap, and outlet signals."
                        ),
                        source_type="mapping",
                        mapping_id=mapping.id,
                        settings_json={"layout": "force", "color_by": "channel"},
                    ),
                    user=user,
                )
                existing = session.exec(
                    select(NetworkWorkspace)
                    .where(NetworkWorkspace.project_id == project_id)
                    .where(NetworkWorkspace.name == "Outlet Retention Network")
                ).one()
        self.add_asset(
            "network_workspace/outlet_retention_network",
            AssetKind.NETWORK_WORKSPACE.value,
            existing.id,
            existing.name,
            "backend.api.network_workspace.create_network_workspace",
        )
        return existing

    def ensure_publication(
        self,
        user: AuthUser,
        project_id: uuid.UUID,
        source: DocumentWorkspace,
    ) -> PublishedDataset:
        from backend.api.publications.create import create_publication
        from backend.models.publishing import PublishedDatasetCreate

        with self.session() as session:
            existing = session.exec(
                select(PublishedDataset)
                .where(PublishedDataset.project_id == project_id)
                .where(PublishedDataset.label == "Weekly Sales Policy Snapshot")
            ).first()
            if existing is None:
                create_publication(
                    project_id,
                    PublishedDatasetCreate(
                        source_type="document_workspace",
                        source_id=source.id,
                        visibility="personal",
                        label="Weekly Sales Policy Snapshot",
                        description=(
                            "Frozen benchmark artifact for citing the current sales definition."
                        ),
                    ),
                    user=user,
                )
                existing = session.exec(
                    select(PublishedDataset)
                    .where(PublishedDataset.project_id == project_id)
                    .where(PublishedDataset.label == "Weekly Sales Policy Snapshot")
                ).one()
        self.add_asset(
            "published_dataset/weekly_sales_policy_snapshot",
            AssetKind.PUBLISHED_DATASET.value,
            existing.id,
            existing.label,
            "backend.api.publications.create_publication",
        )
        return existing

    def ensure_conversation(
        self,
        user: AuthUser,
        project_id: uuid.UUID,
        source: DocumentWorkspace,
    ) -> Conversation:
        from backend.api.research.conversations import create_conversation
        from backend.models.communications.conversations import Conversation

        title = "Search Benchmark Live-Agent Run"
        with self.session() as session:
            existing = session.exec(
                select(Conversation)
                .where(Conversation.project_id == project_id)
                .where(Conversation.user_id == uuid.UUID(user.user_id))
                .where(Conversation.title == title)
            ).first()
            if existing is None:
                from backend.api.research.contracts import CreateConversationRequest

                create_conversation(
                    CreateConversationRequest(project_id=project_id, title=title),
                    user=user,
                )
                existing = session.exec(
                    select(Conversation)
                    .where(Conversation.project_id == project_id)
                    .where(Conversation.user_id == uuid.UUID(user.user_id))
                    .where(Conversation.title == title)
                ).one()
            if existing.seeded_workspace_kind is None:
                existing.seeded_workspace_kind = "document_workspace"
                existing.seeded_workspace_id = source.id
                session.add(existing)
                session.commit()
                session.refresh(existing)
        return existing

    def ensure_report(
        self,
        user: AuthUser,
        project_id: uuid.UUID,
        *,
        datatables: Mapping[str, DataTable],
        documents: Mapping[str, Document],
        transform: Transform,
        published: PublishedDataset,
    ) -> Report:
        from backend.api.reports import create_project_report
        from backend.models.documents.reports import AssetRef, ReportCreate

        title = "Search Benchmark README"
        with self.session() as session:
            existing = session.exec(
                select(Report).where(Report.project_id == project_id).where(Report.title == title)
            ).first()
            if existing is None:
                create_project_report(
                    project_id,
                    ReportCreate(
                        title=title,
                        body_markdown=(
                            "## Definition audit\n\n"
                            "The current weekly sales definition cites the metrics notes, "
                            "the retail orders fact table, and the retention transform. "
                            "This report exists to test search over narrative artifacts "
                            "that cite other Lodge assets."
                        ),
                        asset_refs=[
                            AssetRef(
                                kind=AssetKind.DOCUMENT,
                                id=documents["retail_metrics_operating_notes"].id,
                                label="current policy",
                            ),
                            AssetRef(
                                kind=AssetKind.DATATABLE,
                                id=datatables["retail_orders_fact"].id,
                                label="orders source",
                            ),
                            AssetRef(
                                kind=AssetKind.TRANSFORM,
                                id=transform.id,
                                label="risk transform",
                            ),
                            AssetRef(
                                kind=AssetKind.PUBLISHED_DATASET,
                                id=published.id,
                                label="frozen policy artifact",
                            ),
                        ],
                    ),
                    user=user,
                )
                existing = session.exec(
                    select(Report)
                    .where(Report.project_id == project_id)
                    .where(Report.title == title)
                ).one()
        return existing

    def ensure_tags(
        self,
        user: AuthUser,
        project_id: uuid.UUID,
        specs: Iterable[tuple[AssetKind, uuid.UUID, str, str]],
    ) -> None:
        from backend.api.tags import create_tag
        from backend.models.assets.tags import AssetTagCreate

        def create_missing(
            kind: AssetKind,
            asset_id: uuid.UUID,
            label: str,
            color: str,
        ) -> None:
            with self.session() as session:
                existing = session.exec(
                    select(AssetTag)
                    .where(AssetTag.project_id == project_id)
                    .where(AssetTag.asset_kind == kind.value)
                    .where(AssetTag.asset_id == asset_id)
                    .where(AssetTag.label == label)
                ).first()
                if existing is not None:
                    return
            create_tag(
                project_id,
                AssetTagCreate(asset_kind=kind, asset_id=asset_id, label=label, color=color),
                user=user,
            )

        for kind, asset_id, label, color in specs:
            create_missing(kind, asset_id, label, color)

    def ensure_pins(
        self,
        user: AuthUser,
        project_id: uuid.UUID,
        specs: Iterable[tuple[AssetKind, uuid.UUID]],
    ) -> None:
        from backend.api.assets.pins import create_pin
        from backend.models.projects.asset_pins import ProjectAssetPin, ProjectAssetPinCreate

        def create_missing(kind: AssetKind, asset_id: uuid.UUID, sort_order: int) -> None:
            with self.session() as session:
                existing = session.exec(
                    select(ProjectAssetPin)
                    .where(ProjectAssetPin.project_id == project_id)
                    .where(ProjectAssetPin.asset_kind == kind.value)
                    .where(ProjectAssetPin.asset_id == asset_id)
                ).first()
                if existing is not None:
                    return
            create_pin(
                project_id,
                ProjectAssetPinCreate(asset_kind=kind, asset_id=asset_id, sort_order=sort_order),
                user=user,
            )

        for sort_order, (kind, asset_id) in enumerate(specs):
            create_missing(kind, asset_id, sort_order)

    def ensure_social_signals(
        self,
        user: AuthUser,
        specs: Iterable[tuple[AssetKind, uuid.UUID, str]],
    ) -> None:
        from backend.api.asset_comments.routes import post_asset_comment
        from backend.api.asset_comments.schemas import CommentCreateRequest
        from backend.api.bookmarks import BookmarkUpsertRequest, put_bookmark
        from backend.models.assets.comments import AssetComment

        actor_id = uuid.UUID(user.user_id)
        for kind, asset_id, note in specs:
            put_bookmark(
                kind.value,
                asset_id,
                BookmarkUpsertRequest(note=note, update_note=True),
                user=user,
            )
            with self.session() as session:
                existing = session.exec(
                    select(AssetComment)
                    .where(AssetComment.asset_kind == kind.value)
                    .where(AssetComment.asset_id == asset_id)
                    .where(AssetComment.author_id == actor_id)
                    .where(AssetComment.body == note)
                    .where(col(AssetComment.deleted_at).is_(None))
                ).first()
                if existing is not None:
                    continue
            post_asset_comment(
                kind.value,
                asset_id,
                CommentCreateRequest(body=note),
                user=user,
            )

    def ensure_glossary(
        self,
        project_id: uuid.UUID,
        owner_id: uuid.UUID,
        datatables: Mapping[str, DataTable],
        documents: Mapping[str, Document],
        transform: Transform,
    ) -> None:
        specs = [
            (
                "Comparable Sales",
                "Weekly sales excluding outlet stores and stores opened in the last 13 weeks.",
                AssetKind.DOCUMENT,
                documents["retail_metrics_operating_notes"].id,
            ),
            (
                "Retention Risk Score",
                "Customer-level risk score materialized by the retention transform.",
                AssetKind.TRANSFORM,
                transform.id,
            ),
            (
                "Net Sales",
                "Gross sales after refunds; the canonical sales amount for current reporting.",
                AssetKind.DATATABLE,
                datatables["retail_orders_fact"].id,
            ),
        ]
        with self.session() as session:
            for term, definition, kind, asset_id in specs:
                row = session.exec(
                    select(GlossaryTerm)
                    .where(GlossaryTerm.project_id == project_id)
                    .where(GlossaryTerm.term == term)
                ).first()
                if row is None:
                    row = create_term(
                        session,
                        term=term,
                        definition=definition,
                        project_id=project_id,
                        owner_id=owner_id,
                    )
                existing_link = session.exec(
                    select(AssetGlossaryTerm)
                    .where(AssetGlossaryTerm.asset_kind == kind.value)
                    .where(AssetGlossaryTerm.asset_id == asset_id)
                    .where(AssetGlossaryTerm.term_id == row.id)
                ).first()
                if existing_link is None:
                    attach_term(session, asset_kind=kind, asset_id=asset_id, term_id=row.id)
            session.commit()

    def ensure_quality_signals(self, owner_id: uuid.UUID, table: DataTable) -> None:
        with self.session() as session:
            rule = session.exec(
                select(DataQualityRule)
                .where(DataQualityRule.asset_kind == AssetKind.DATATABLE.value)
                .where(DataQualityRule.asset_id == table.id)
                .where(DataQualityRule.name == "net_sales is non-negative")
            ).first()
            if rule is None:
                rule = create_rule(
                    session,
                    asset_kind=AssetKind.DATATABLE,
                    asset_id=table.id,
                    name="net_sales is non-negative",
                    rule_type="range",
                    config={"column": "net_sales", "min": 0},
                    description="Benchmark quality rule for sales facts.",
                    required=True,
                    created_by=owner_id,
                )
            existing_run = session.exec(
                select(QualityRun)
                .where(QualityRun.rule_id == rule.id)
                .where(QualityRun.message == "Benchmark seed validation passed")
            ).first()
            if existing_run is None:
                record_quality_run(
                    session,
                    rule=rule,
                    outcome="pass",
                    metric={"checked_rows": table.row_count, "violations": 0},
                    message="Benchmark seed validation passed",
                )
            session.commit()

    def add_asset(
        self,
        asset_ref: str,
        kind: str,
        asset_id: uuid.UUID,
        label: str,
        creation_path: str,
    ) -> None:
        self.assets[asset_ref] = SeededAsset(
            kind=kind,
            id=str(asset_id),
            label=label,
            creation_path=creation_path,
        )

    def record_gap_once(self, gap: FixtureGap) -> None:
        if gap not in self.fixture_gaps:
            self.fixture_gaps.append(gap)


def write_seed_outputs(output_dir: Path, manifest: Mapping[str, Any]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    )
    (output_dir / "judgments.json").write_text(
        json.dumps(manifest["judgments"], indent=2, sort_keys=True) + "\n"
    )
    (output_dir / "resolved_judgments.json").write_text(
        json.dumps(manifest["resolved_judgments"], indent=2, sort_keys=True) + "\n"
    )


async def embed_seeded_documents(engine: Any, project_id: uuid.UUID) -> None:
    """Embed every seeded document's chunks into DOCUMENT_VECTOR_COLLECTION.

    Reuses the production asset-graph embed/wipe/upsert helper so the seeded
    project exercises the exact vector path the agent search engine queries.
    Skips with a warning when no embedder is configured (name-match and graph
    candidates still work without vectors).
    """
    from backend.core.embeddings.factory import build_embedding_provider
    from backend.core.llm.dispatch import get_active_embedder
    from backend.core.settings.store import load_overrides
    from backend.core.vectors.pgvector import PgVectorStore
    from backend.models.projects.projects import get_project_tenant_id
    from backend.modules.asset_graph.assets.document_vectors import _rematerialize_vectors

    with Session(engine) as session:
        load_overrides(session)
        try:
            embedder = build_embedding_provider(get_active_embedder(session))
        except Exception as exc:  # noqa: BLE001 - embedder is optional for seeding
            print(f"Skipping vector embedding step (no active embedder): {exc}")
            return
        vectors = PgVectorStore(connection_string=settings.pgvector_connection_string)
        tenant_id = get_project_tenant_id(session, project_id)
        documents = session.exec(
            select(Document).where(Document.project_id == project_id)
        ).all()
        total_chunks = 0
        embedded_documents = 0
        for document in documents:
            chunks = list(
                session.exec(
                    select(DocumentChunk)
                    .where(DocumentChunk.document_id == document.id)
                    .order_by(col(DocumentChunk.chunk_index).asc())
                ).all()
            )
            if not chunks:
                continue
            raw_filename = document.title or document.source_path or f"document-{document.id}"
            total_chunks += await _rematerialize_vectors(
                embedder=embedder,
                vector_store=vectors,
                document_id=document.id,
                project_id=project_id,
                tenant_id=tenant_id,
                filename=raw_filename.replace("\n", " ").replace("\r", " "),
                chunks=chunks,
            )
            embedded_documents += 1
        print(
            f"Embedded {total_chunks} chunks across {embedded_documents} documents into pgvector"
        )


def create_backup(backup_path: Path) -> None:
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    db_url = settings.database_url.replace("+asyncpg", "")
    pg_dump = pg_dump_command()
    subprocess.run(
        [pg_dump, "--format=custom", f"--file={backup_path}", db_url],
        check=True,
    )


def pg_dump_command() -> str:
    """Return a pg_dump binary compatible with host-native Postgres.app setups."""

    candidates = [
        Path("/Applications/Postgres.app/Contents/Versions/latest/bin/pg_dump"),
        Path("/Applications/Postgres.app/Contents/Versions/17/bin/pg_dump"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    from_path = shutil.which("pg_dump")
    if from_path is None:
        raise RuntimeError("pg_dump is not on PATH and Postgres.app pg_dump was not found")
    return from_path


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for manifest.json and judgments.json.",
    )
    parser.add_argument(
        "--backup",
        type=Path,
        default=None,
        help="Optional pg_dump custom-format backup path after seeding.",
    )
    parser.add_argument(
        "--reset-project",
        action="store_true",
        help=f"Delete and recreate the exact project named {PROJECT_NAME!r}.",
    )
    return parser.parse_args(argv)


def _require_local_database() -> None:
    """The seeder creates an admin user with a fixed dev password; refuse
    to run against anything but a local database unless explicitly forced."""
    from sqlalchemy.engine import make_url

    host = make_url(settings.database_url).host or "localhost"
    if host in {"localhost", "127.0.0.1", "::1"}:
        return
    if os.environ.get("LODGE_SEED_BENCHMARK_ALLOW_REMOTE") == "1":
        return
    raise SystemExit(
        f"refusing to seed benchmark fixtures against non-local database host {host!r}; "
        "set LODGE_SEED_BENCHMARK_ALLOW_REMOTE=1 to override."
    )


async def async_main(argv: list[str]) -> int:
    args = parse_args(argv)
    _require_local_database()
    sync_url = settings.database_url.replace("+asyncpg", "")
    engine = create_engine(sync_url, echo=settings.database_echo)
    set_session_factory(lambda: Session(engine))
    # A single-threaded tool: its control work can share the one engine.
    set_control_session_factory(lambda: Session(engine))
    seeder = SearchBenchmarkSeeder(engine=engine)
    manifest = seeder.seed(reset_project=args.reset_project)
    await embed_seeded_documents(engine, uuid.UUID(manifest["project"]["id"]))
    write_seed_outputs(args.output_dir, manifest)
    if args.backup is not None:
        create_backup(args.backup)
    print(f"Seeded project: {manifest['project']['name']} ({manifest['project']['id']})")
    print(f"Wrote manifest: {args.output_dir / 'manifest.json'}")
    print(f"Wrote judgments: {args.output_dir / 'judgments.json'}")
    if args.backup is not None:
        print(f"Wrote backup: {args.backup}")
    if manifest["fixture_gaps"]:
        print("Fixture gaps recorded in manifest:")
        for gap in manifest["fixture_gaps"]:
            print(f"  - {gap['area']}: {gap['reason']}")
    return 0


def main() -> int:
    return asyncio.run(async_main(sys.argv[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
