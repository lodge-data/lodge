"""Tests for the rule evaluator dispatch + per-type handlers."""

# ruff: noqa: F401

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.quality import (
    ColumnStatistics,
    ReferentialIntegrityStatistics,
    create_rule,
    evaluate_rule,
)

pytestmark = pytest.mark.unit


def _doc(session: Session, project: Project, chunks: int = 5) -> Document:
    d = Document(
        project_id=project.id,
        title=f"doc-{uuid.uuid4()}",
        source_path="/x",
        chunk_count=chunks,
    )
    session.add(d)
    session.commit()
    session.refresh(d)
    return d


def create_rule_model(
    *, asset_kind: AssetKind, rule_type: str, config: dict | None = None
) -> DataQualityRule:
    return DataQualityRule(
        id=uuid.uuid4(),
        asset_kind=asset_kind.value,
        asset_id=uuid.uuid4(),
        name=f"{rule_type}-{uuid.uuid4().hex[:6]}",
        rule_type=rule_type,
        config=config,
    )


def column_stats(
    *,
    column_name: str,
    data_source: str = "transaction",
    min_value=None,
    max_value=None,
    sample_values: list | None = None,
) -> ColumnStatistics:
    samples = (
        sample_values
        if sample_values is not None
        else [value for value in (min_value, max_value) if value is not None]
    )
    return ColumnStatistics(
        column_name=column_name,
        data_source=data_source,
        row_count=3,
        non_null_count=3,
        null_count=0,
        distinct_non_null_count=3,
        duplicate_non_null_count=0,
        min_value=min_value,
        max_value=max_value,
        sample_values=samples,
        duplicate_value_sample=[],
    )


def _table(session: Session, project: Project, rows: int = 10) -> DataTable:
    t = DataTable(
        project_id=project.id,
        display_name="t",
        pg_table_name=f"t_{uuid.uuid4().hex[:6]}",
        columns=[],
        row_count=rows,
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


__all__ = [name for name in globals() if not name.startswith("__")]
