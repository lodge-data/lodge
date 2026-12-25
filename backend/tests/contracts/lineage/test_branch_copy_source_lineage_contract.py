"""A visible entity's lineage must reach its retained source identities."""

import pytest
from tests.api.apps.test_lineage_inherited_sources import (
    test_working_copy_lineage_reads_retained_sources as _assert_retained_source_lineage,
)


@pytest.mark.integration
@pytest.mark.parametrize("merged", [False, True])
def test_branch_copy_source_lineage_is_reachable(admin_client, db_session, project, merged):
    _assert_retained_source_lineage(admin_client, db_session, project, merged)
