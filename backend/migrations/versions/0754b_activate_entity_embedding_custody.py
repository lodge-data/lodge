"""Activate governed encoder custody after every encoder-writing runtime converges."""

from alembic import op
from sqlalchemy import text

from backend.migrations.model_serving_schema_custody import (
    install_serving_schema,
    verify_serving_schema,
)

revision = "0754b"
down_revision = "0754a"
branch_labels = None
depends_on = None
requires_runtime_convergence = True


def _verify_preparation() -> None:
    valid = op.get_bind().scalar(
        text(
            """
            SELECT EXISTS(
                SELECT 1 FROM pg_attribute a
                JOIN pg_constraint c ON c.conrelid=a.attrelid
                  AND c.conname='fk_entity_embeddings_inference_request'
                JOIN pg_index i ON i.indrelid=a.attrelid
                  AND i.indexrelid=to_regclass('public.ix_entity_embeddings_inference_request')
                WHERE a.attrelid='public.entity_embeddings'::regclass
                  AND a.attname='inference_request_id' AND NOT a.attisdropped
                  AND a.atttypid='uuid'::regtype AND NOT a.attnotnull
                  AND NOT a.atthasdef AND a.attgenerated='' AND a.attidentity=''
                  AND c.contype='f' AND c.convalidated AND NOT c.condeferrable
                  AND c.conkey=ARRAY[a.attnum] AND c.confdeltype='n'
                  AND c.confrelid='public.model_inference_requests'::regclass
                  AND c.confkey=ARRAY[(SELECT attnum FROM pg_attribute
                      WHERE attrelid='public.model_inference_requests'::regclass
                        AND attname='id' AND NOT attisdropped)]
                  AND i.indisvalid AND i.indisready AND NOT i.indisunique
                  AND i.indnkeyatts=1 AND i.indnatts=1 AND i.indkey[0]=a.attnum
                  AND pg_get_expr(i.indpred,i.indrelid)='(inference_request_id IS NOT NULL)'
            )
            """
        ),
    )
    verify_serving_schema(op)
    if not valid:
        raise RuntimeError("Entity embedding custody preparation is incomplete or incompatible")


def upgrade() -> None:
    _verify_preparation()
    install_serving_schema(op, "active")
    verify_serving_schema(op, active=True)


def downgrade() -> None:
    # Requires guarded runtime hold: old readers remain incompatible with protected history.
    _verify_preparation()
    install_serving_schema(op, "prepared", allow_deactivation=True)
    verify_serving_schema(op, active=False)
