"""Tenant-wide access vocabulary, activation half.

Qualifies the dimension keys, swaps the per-project uniqueness and foreign keys
for tenant-wide ones, moves the access functions from "same project" to "same
tenant", and installs dimension unification. The previous release cannot run
against any of that, so this revision activates only after every API container
and unfinished worker execution runs the release that resolves dimensions
through the name bindings (revision 0828). See
``backend/migrations/tenant_access_activation.py``.
"""

from backend.migrations import tenant_access_activation

revision = "0829"
down_revision = "0828"
branch_labels = None
depends_on = None
requires_runtime_convergence = True


def upgrade() -> None:
    tenant_access_activation.upgrade()


def downgrade() -> None:
    tenant_access_activation.downgrade()
