"""Inherit protected properties from layered records merged into Main."""

from pathlib import Path

from alembic import op

revision = "0838_branch_property_main"
down_revision = "0837"
branch_labels = None
depends_on = None

_SOURCE = Path(__file__).parents[1] / "sql" / "0694_access_property_values.sql"
_START = "CREATE FUNCTION lodge_private.inherit_branch_property_access() RETURNS trigger"
_END = "CREATE TRIGGER zz_lodge_branch_property_access"
_ORIGINAL = (
    "OR source.project_branch_id IS NOT NULL OR source.tenant_id IS DISTINCT FROM copy.tenant_id"
)
_LAYERED_MAIN = """OR (source.project_branch_id IS NOT NULL AND NOT (
           NEW.resource_kind IN ('entity', 'relationship') AND EXISTS (
               SELECT 1 FROM public.project_main_members m
               WHERE m.branch_id = source.project_branch_id
                 AND m.project_id = NEW.project_id
                 AND m.tenant_id IS NOT DISTINCT FROM source.tenant_id
                 AND m.state = 'member'
           )
       )) OR source.tenant_id IS DISTINCT FROM copy.tenant_id"""


def _function(*, layered_main: bool) -> str:
    source = _SOURCE.read_text()
    function = source[source.index(_START) : source.index(_END)].strip()
    if function.count(_ORIGINAL) != 1:
        raise RuntimeError("Unexpected branch property access function")
    if layered_main:
        function = function.replace(_ORIGINAL, _LAYERED_MAIN)
        function = function.replace(
            "same project, tenant and logical family, and not itself a copy.",
            "same project, tenant and logical family, owned by Main.",
        )
    return function.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def upgrade() -> None:
    op.execute(_function(layered_main=True))


def downgrade() -> None:
    op.execute(_function(layered_main=False))
