"""Retain the exact inference receipt that produced each governed entity vector."""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries
from backend.migrations.model_serving_schema_custody import (
    prepare_serving_schema,
    remove_serving_schema,
)
from backend.migrations.ontology_studio_prepare import prepare_ontology_studio

revision = "0754a"
down_revision = "0754"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_embeddings_inference_request"
_CONSTRAINT = "fk_entity_embeddings_inference_request"


class _StudioPreparationOperations:
    def get_bind(self):
        return op.get_bind()

    def execute(self, statement: str) -> None:
        execute_with_lock_retries(
            op,
            ["SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s'; " + statement],
            attempts=3,
        )


def _serving_input_floors(*, enabled: bool) -> None:
    if enabled:
        prepare_serving_schema(op)
    else:
        remove_serving_schema(op)


def upgrade() -> None:
    # Fewer than eight attempts defer to the next rollout without cancelling readers.
    execute_with_lock_retries(
        op,
        [
            f"""
            SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s';
            ALTER TABLE public.entity_embeddings
                ADD COLUMN IF NOT EXISTS inference_request_id uuid;
            DO $custody$
            DECLARE column_number smallint;
            BEGIN
                SELECT attnum INTO column_number FROM pg_attribute
                WHERE attrelid='public.entity_embeddings'::regclass
                  AND attname='inference_request_id' AND NOT attisdropped
                  AND atttypid='uuid'::regtype AND NOT attnotnull
                  AND NOT atthasdef AND attgenerated='' AND attidentity='';
                IF column_number IS NULL THEN
                    RAISE EXCEPTION 'Unexpected entity embedding inference custody column';
                END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid='public.entity_embeddings'::regclass
                      AND conname='{_CONSTRAINT}') THEN
                    ALTER TABLE public.entity_embeddings ADD CONSTRAINT {_CONSTRAINT}
                        FOREIGN KEY(inference_request_id)
                        REFERENCES public.model_inference_requests(id) ON DELETE SET NULL NOT VALID;
                ELSIF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid='public.entity_embeddings'::regclass
                      AND conname='{_CONSTRAINT}' AND contype='f'
                      AND conkey=ARRAY[column_number]
                      AND confrelid='public.model_inference_requests'::regclass
                      AND confkey=ARRAY[(SELECT attnum FROM pg_attribute
                          WHERE attrelid='public.model_inference_requests'::regclass
                            AND attname='id' AND NOT attisdropped)]
                      AND confdeltype='n' AND NOT condeferrable) THEN
                    RAISE EXCEPTION 'Unexpected entity embedding inference custody constraint';
                END IF;
            END $custody$;
            """
        ],
        attempts=3,
    )
    _serving_input_floors(enabled=True)
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        table_name="entity_embeddings",
        schema="public",
        columns=["inference_request_id"],
        where=sa.text("inference_request_id IS NOT NULL"),
        expected_fragments=(
            "using btree (inference_request_id)",
            "where (inference_request_id is not null)",
        ),
        unexpected_fragments=("create unique index",),
    )
    # Validation permits ordinary reads/writes; both lock acquisition and scan are bounded.
    execute_with_lock_retries(
        op,
        [
            "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5min'; "
            f"ALTER TABLE public.entity_embeddings VALIDATE CONSTRAINT {_CONSTRAINT}"
        ],
        attempts=3,
    )

    prepare_ontology_studio(_StudioPreparationOperations())


def downgrade() -> None:
    _serving_input_floors(enabled=False)
    drop_index_concurrently(op, _INDEX, schema="public")
    execute_with_lock_retries(
        op,
        [
            "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s'; "
            f"ALTER TABLE public.entity_embeddings DROP CONSTRAINT IF EXISTS {_CONSTRAINT}; "
            "ALTER TABLE public.entity_embeddings DROP COLUMN IF EXISTS inference_request_id"
        ],
        attempts=3,
    )
