"""Tenant-wide access vocabulary, additive half.

Cross-project links combine the access tuples of both endpoints, which only
works when every tuple names the same vocabulary. The October access release
had deliberately made tenant-defined markings per-project keys; this moves the
vocabulary back to the tenant while keeping that release's rules.

This revision only adds what the previous release cannot notice, so it runs
while the old code still serves: the project name bindings (backfilled from
the current keys), the helper functions, a trigger that binds each dimension the
old code inserts, and concurrent indexes. Revision 0829 does the rest after every
container has converged. See ``backend/migrations/tenant_access_vocabulary.py``.
"""

from backend.migrations import tenant_access_vocabulary

revision = "0828"
down_revision = "0827"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tenant_access_vocabulary.upgrade()


def downgrade() -> None:
    tenant_access_vocabulary.downgrade()
