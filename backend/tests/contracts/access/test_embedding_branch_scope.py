"""Every ANN query must apply its pool's branch visibility and bind its scope."""

import uuid
from pathlib import Path

import pytest

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.branch_scope_sql import branch_overlay_predicate_sql
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import CandidatePool
from backend.modules.ontology.identity_resolution.type_scope import TypeCandidateScope

pytestmark = pytest.mark.contract
CANDIDATES = Path(__file__).resolve().parents[3] / "modules/ontology/identity_resolution/candidates"


def test_embedding_pools_scope_local_and_cross_project_reads() -> None:
    scope = TypeCandidateScope(True, (), (), False)
    with project_branch_scope(uuid.uuid4()):
        local = CandidatePool(uuid.uuid4(), scope)
        remote = CandidatePool(uuid.uuid4(), scope, param_prefix="target_", main_only=True)
        overlay = branch_overlay_predicate_sql("em", table="entity_embeddings")
        main = main_owned_sql("em", table="entity_embeddings")
        assert overlay != main
        assert overlay in local.embedding_predicate("em")
        assert main in remote.embedding_predicate("em")
        assert overlay not in remote.embedding_predicate("em")


def test_embedding_sql_namespaces_local_and_remote_resolution_caches() -> None:
    predicates = {
        "embedding_refresh.py": ('branch_resource_overlay_predicate_sql("e"',),
        "embedding_blocking.py": ('pool.embedding_predicate("em")',),
        "postgres_ann.py": (
            'source.embedding_predicate("a")',
            'neighbour.embedding_predicate("b")',
            'source.embedding_predicate("b")',
        ),
        "remote_ann.py": ('branch_overlay_predicate_sql("embedding", table="entity_embeddings")',),
    }
    for name, guards in predicates.items():
        source = (CANDIDATES / name).read_text()
        for guard in guards:
            assert guard in source, f"{name} omits {guard}"
        assert "branch_scope_sql_params()" in source, f"{name} omits the branch binding"
    remote = (CANDIDATES / "remote_ann.py").read_text()
    assert "project_branch_id=current_project_branch_id()" in remote
    assert 'str(project_branch_id or "main")' in remote
