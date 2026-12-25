"""Isolated ORM metadata for historical access migration scenarios.

Retired tables must never enter the active model or branch inventory. Parent
stubs resolve historical foreign keys without copying current runtime tables.
These definitions are mapped for migration tests, never used to create schema.
"""

from typing import ClassVar

from sqlalchemy import Column, MetaData, Table, Uuid
from sqlmodel import SQLModel


class LegacySQLModel(SQLModel):
    metadata: ClassVar[MetaData] = MetaData()


for _parent in (
    "users",
    "groups",
    "projects",
    "identity_namespaces",
    "role_definitions",
    "asset_edges",
    "tenants",
):
    Table(_parent, LegacySQLModel.metadata, Column("id", Uuid, primary_key=True))
