"""Allow M1 publication and serving profiles after model runtimes converge."""

from alembic import op
from sqlalchemy import text

revision = "0833_m1_models"
down_revision = "0832"
branch_labels = None
depends_on = None
requires_runtime_convergence = True


def _publication_fields(*, allow_m1: bool) -> None:
    connection = op.get_bind()
    definition = connection.scalar(
        text(
            "SELECT pg_get_functiondef("
            "'public.lodge_model_publication(text,text,text)'::regprocedure)"
        )
    )
    previous = "'calibration','precision_shortfall_accepted']"
    expanded = "'calibration','precision_shortfall_accepted','m1_quality_accepted']"
    source, target = (previous, expanded) if allow_m1 else (expanded, previous)
    if definition is None or definition.count(source) != 1:
        raise RuntimeError("Model publication receiver changed; refusing an unsafe migration")
    op.execute(definition.replace(source, target, 1))


def upgrade() -> None:
    _publication_fields(allow_m1=True)
    op.drop_constraint(
        "platform_model_publications_role_check", "platform_model_publications", type_="check"
    )
    op.create_check_constraint(
        "platform_model_publications_role_check",
        "platform_model_publications",
        "role IN ('entity_extractor','entity_encoder','resolution_scorer')",
    )
    op.drop_constraint("ck_serving_profile_runtime_kind", "model_serving_profiles", type_="check")
    op.create_check_constraint(
        "ck_serving_profile_runtime_kind",
        "model_serving_profiles",
        "runtime_kind IN ('builtin_tabular','lodge_m1_extractor','lodge_m2_encoder',"
        "'lodge_m3_resolver')",
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM platform_model_publications "
            "WHERE role='entity_extractor')"
        )
    ):
        raise RuntimeError("Withdraw and remove M1 publications before downgrading")
    if connection.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM model_serving_profiles "
            "WHERE runtime_kind='lodge_m1_extractor')"
        )
    ):
        raise RuntimeError("Remove M1 serving profiles before downgrading")
    _publication_fields(allow_m1=False)
    op.drop_constraint("ck_serving_profile_runtime_kind", "model_serving_profiles", type_="check")
    op.create_check_constraint(
        "ck_serving_profile_runtime_kind",
        "model_serving_profiles",
        "runtime_kind IN ('builtin_tabular','lodge_m2_encoder','lodge_m3_resolver')",
    )
    op.drop_constraint(
        "platform_model_publications_role_check", "platform_model_publications", type_="check"
    )
    op.create_check_constraint(
        "platform_model_publications_role_check",
        "platform_model_publications",
        "role IN ('entity_encoder','resolution_scorer')",
    )
