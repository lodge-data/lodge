"""Resolve every physical branch instance of an exact logical table."""

import uuid

from sqlalchemy import text
from sqlmodel import Session


def row_rule_tables(session: Session, project_id: uuid.UUID, table_id: uuid.UUID):
    return session.execute(
        text(
            "WITH selected AS (SELECT coalesce((SELECT logical_asset_id "
            "FROM lodge_private.asset_access_instances WHERE project_id=:p "
            "AND asset_kind='datatable' AND asset_id=:t),CAST(:t AS uuid)) AS logical_id) "
            "SELECT t.id,t.project_branch_id FROM data_tables t CROSS JOIN selected s "
            "LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=t.project_id "
            "AND i.asset_kind='datatable' AND i.asset_id=t.id "
            "WHERE t.project_id=:p AND coalesce(i.logical_asset_id,t.id)=s.logical_id "
            "ORDER BY t.project_branch_id NULLS FIRST,t.id"
        ),
        {"p": project_id, "t": table_id},
    ).all()
