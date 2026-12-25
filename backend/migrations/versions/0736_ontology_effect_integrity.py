"""Preserve protected operation inputs, series and entity-merge values."""

from pathlib import Path

from alembic import op

from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql

revision = "0736"
down_revision = "0734"
branch_labels = None
depends_on = None


def _relationship_scope() -> str:
    main = main_owned_sql("r", table="entity_relationships")
    branch = branch_owned_sql("r", param="branch").replace(":branch", "p_branch")
    return (
        f"((p_branch IS NULL AND {main}) OR (p_branch IS NOT NULL AND "
        f"({branch} OR ({main} AND NOT EXISTS (SELECT 1 FROM public.project_branch_changes c "
        "WHERE c.branch_id=p_branch AND c.resource_kind='relationship' "
        "AND c.logical_resource_id=r.id)))))"
    )


def upgrade() -> None:
    folder = Path(__file__).parents[1] / "sql"
    for name in (
        "0736_effect_input_access.sql",
        "0736_merge_protected_values.sql",
        "0736_manual_identifier_lookup.sql",
    ):
        source = (folder / name).read_text()
        main = main_owned_sql("c", table="entity_identifier_claims")
        branch = branch_owned_sql("c", param="branch").replace(":branch", "p_branch")
        claim_scope = (
            f"((p_branch IS NULL AND {main}) OR (p_branch IS NOT NULL AND ({main} OR {branch})))"
        )
        op.execute(
            source.replace("__RELATIONSHIP_SCOPE__", _relationship_scope()).replace(
                "__CLAIM_SCOPE__", claim_scope
            )
        )


def downgrade() -> None:
    raise RuntimeError("Protected operation and merge values cannot be discarded")
