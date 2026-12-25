"""Pre-existing content cannot become grant authority merely because a worker reads it."""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer
from backend.modules.permissions.data_access.principal_facts import candidate_principals, user_roles
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    FieldValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.tests.integration.access.test_access_rules_engine import _run
from backend.tests.support.data_access import access_fixture as access_fixture


def _keys(session, f):
    return set(
        session.scalars(
            text(
                "SELECT key_id FROM access_principal_grants WHERE project_id=:p AND principal_id=:u"
            ),
            {"p": f.project, "u": f.principal.principal_id},
        )
    )


def test_existing_untrusted_content_requires_review_then_exact_authorized_changes(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        record = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Person",
            properties={"team": "first"},
        )
        session.add(record)
        session.flush()
        target = record.id
        parent = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Linked parent",
        )
        session.add(parent)
        session.flush()
        session.add(
            EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=parent.id,
                to_entity_id=record.id,
                relationship_type="member_of",
            )
        )
        session.flush()
        session.execute(
            text(
                "INSERT INTO access_principal_links(tenant_id,project_id,"
                "principal_kind,principal_id,entity_id) VALUES(:t,:p,'user',:u,"
                ":e)"
            ),
            {"t": f.tenant, "p": f.project, "u": f.principal.principal_id, "e": parent.id},
        )
        stored = create_rule(
            session,
            f.project,
            Actor(uuid.UUID(f.principal.principal_id), administrator=True),
            name="Team",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(
                                RelationshipStep(
                                    relationship_type="member_of", direction="outgoing"
                                ),
                            ),
                            value=FieldValues(path=("properties", "team")),
                        ),
                    ),
                ),
            ),
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _keys(session, f) == set()
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,"
                "dimension_id,holder_kind,holder_id,may_grant) VALUES(:t,:p,:d,"
                "'user',:u,true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )
        approval = uuid.uuid4()
        session.execute(
            text(
                "INSERT INTO access_input_approvals(id,tenant_id,project_id,"
                "rule_id,rule_version,actor_id,source_kind) VALUES(:id,:t,:p,:r,"
                "1,:u,'existing')"
            ),
            {
                "id": approval,
                "t": f.tenant,
                "p": f.project,
                "r": stored.id,
                "u": f.principal.principal_id,
            },
        )
        session.execute(
            text(
                "INSERT INTO access_work(tenant_id,project_id,kind,payload,"
                "requested_by) VALUES(:t,:p,'input_approve',"
                "jsonb_build_object('approval_id',CAST(:id AS text)),:u)"
            ),
            {"t": f.tenant, "p": f.project, "id": approval, "u": f.principal.principal_id},
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _keys(session, f) == {f.first}
        session.execute(
            text("UPDATE entities SET canonical_name='Still trusted' WHERE id=:id"), {"id": target}
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _keys(session, f) == {f.first}
        with grant_input_writer(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            kind="entity",
            target_ids=[target],
        ):
            session.execute(
                text(
                    "UPDATE entities SET properties='{"
                    + '"team":"second"'
                    + "}'::jsonb WHERE id=:id"
                ),
                {"id": target},
            )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _keys(session, f) == {f.second}
        session.execute(
            text("DELETE FROM access_key_authorities WHERE project_id=:p"), {"p": f.project}
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _keys(session, f) == set(), (
            "withdrawn authority cannot continue authorizing existing evidence"
        )


def test_foreign_tenant_builtin_role_never_becomes_project_authority(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        role = session.scalar(
            text(
                "SELECT id FROM role_definitions WHERE tenant_id IS NULL AND "
                "project_id IS NULL LIMIT 1"
            )
        )
        assert role is not None
        grant = TenantRoleGrant(
            tenant_id=uuid.uuid4(), user_id=uuid.UUID(f.principal.principal_id), role_id=role
        )
        session.add(grant)
        session.flush()
        assert role not in user_roles(session, f.project, uuid.UUID(f.principal.principal_id))
        grant.tenant_id = f.tenant
        session.add(grant)
        session.flush()
        assert role in user_roles(session, f.project, uuid.UUID(f.principal.principal_id))
        assert ("user", f.principal.principal_id) in candidate_principals(session, f.project)
        session.rollback()


def test_project_owner_holds_the_builtin_admin_role(owner_engine, access_fixture):
    f = access_fixture
    user = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        admin = session.scalar(
            text(
                "SELECT id FROM role_definitions WHERE builtin AND key='admin' "
                "AND scope='project' AND project_id IS NULL"
            )
        )
        assert admin is not None
        owner = session.scalar(text("SELECT owner_id FROM projects WHERE id=:p"), {"p": f.project})
        assert owner == user
        session.execute(
            text("DELETE FROM project_members WHERE project_id=:p AND user_id=:u"),
            {"p": f.project, "u": user},
        )
        # The owner holds no member row, yet a grant to Admin must reach them.
        assert admin in user_roles(session, f.project, user)
        other = session.scalar(
            text("SELECT id FROM users WHERE id<>:u AND tenant_id IS NOT DISTINCT FROM :t LIMIT 1"),
            {"u": user, "t": f.tenant},
        )
        if other is not None:
            session.execute(
                text("UPDATE projects SET owner_id=:o WHERE id=:p"), {"o": other, "p": f.project}
            )
            assert admin not in user_roles(session, f.project, user)
        session.rollback()


def test_approved_source_requires_exact_active_run_pin_and_lease(owner_engine, access_fixture):
    from datetime import timedelta

    import pytest
    from sqlalchemy.exc import DBAPIError

    from backend.models.access.users import User
    from backend.models.assets.materializations import AssetMaterialization
    from backend.models.base import utcnow
    from backend.models.tables.data_tables import DataTable
    from backend.models.tables.tabular_ontology import (
        TabularOntologyMapping,
        TabularOntologyMaterializationRun,
    )
    from backend.models.tables.transactions import DataTableTransaction
    from backend.tests.integration.access.test_access_grant_input_guard import _change, _setup

    f = access_fixture
    with Session(owner_engine) as session:
        target = _setup(session, f)
        table = DataTable(
            project_id=f.project,
            tenant_id=f.tenant,
            display_name="Trusted source",
            pg_table_name=f"source_{uuid.uuid4().hex}",
        )
        session.add(table)
        session.flush()
        transaction = DataTableTransaction(
            datatable_id=table.id,
            tenant_id=f.tenant,
            transaction_type="snapshot",
            parquet_object_key="test/input.parquet",
            idempotency_key=uuid.uuid4().hex,
            committed_at=utcnow(),
            committed_by=uuid.UUID(f.principal.principal_id),
        )
        session.add(transaction)
        session.flush()
        mapping = TabularOntologyMapping(
            project_id=f.project,
            tenant_id=f.tenant,
            datatable_id=table.id,
            name="Trusted mapping",
            schema_fingerprint="a" * 64,
        )
        session.add(mapping)
        session.flush()
        materialization = AssetMaterialization(
            project_id=f.project,
            tenant_id=f.tenant,
            asset_kind="datatable",
            asset_id=table.id,
            metadata_json={"transaction_id": str(transaction.id)},
        )
        approver = User(
            display_name="Source approver",
            tenant_id=f.tenant,
            email=f"approver-{uuid.uuid4().hex}@example.test",
        )
        session.add_all([materialization, approver])
        session.flush()
        run = TabularOntologyMaterializationRun(
            project_id=f.project,
            tenant_id=f.tenant,
            datatable_id=table.id,
            mapping_id=mapping.id,
            source_transaction_id=transaction.id,
            schema_fingerprint="a" * 64,
            actor_id=uuid.UUID(f.principal.principal_id),
            lease_token=uuid.uuid4(),
            lease_expires_at=utcnow() + timedelta(minutes=10),
        )
        session.add(run)
        session.flush()
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,"
                "dimension_id,holder_kind,holder_id,may_grant) VALUES(:t,:p,:d,"
                "'user',:u,true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": approver.id},
        )
        approval = uuid.uuid4()
        rule = session.scalar(
            text("SELECT id FROM access_rules WHERE project_id=:p"), {"p": f.project}
        )
        session.execute(
            text(
                "INSERT INTO access_input_approvals(id,tenant_id,project_id,"
                "rule_id,rule_version,actor_id,source_kind,mapping_id,"
                "materialization_id,source_snapshot,completed_at) "
                "SELECT :id,:t,:p,:r,1,:u,'mapping',m.id,a.id,"
                "jsonb_build_object('mapping',to_jsonb(m),'materialization',"
                "to_jsonb(a)),now() "
                "FROM tabular_ontology_mappings m JOIN asset_materializations a "
                "ON a.id=:a WHERE m.id=:m"
            ),
            {
                "id": approval,
                "t": f.tenant,
                "p": f.project,
                "r": rule,
                "u": approver.id,
                "a": materialization.id,
                "m": mapping.id,
            },
        )
        kwargs = {
            "kind": "entity",
            "target_ids": [target],
            "run_id": run.id,
            "lease_token": run.lease_token,
            "mapping_id": mapping.id,
            "materialization_id": materialization.id,
        }
        with pytest.raises(DBAPIError), session.begin_nested():
            with grant_input_writer(
                session,
                f.project,
                uuid.UUID(f.principal.principal_id),
                **{**kwargs, "lease_token": uuid.uuid4()},
            ):
                _change(session, target)
        with grant_input_writer(session, f.project, uuid.UUID(f.principal.principal_id), **kwargs):
            _change(session, target)
        assert (
            session.scalar(
                text(
                    "SELECT approval_id FROM lodge_private.access_input_evidence "
                    "WHERE rule_id=:r AND target_id=:id"
                ),
                {"r": rule, "id": target},
            )
            == approval
        )
        session.execute(
            text(
                "UPDATE tabular_ontology_mappings SET "
                "mapping_config=jsonb_build_object('changed',true) WHERE id=:id"
            ),
            {"id": mapping.id},
        )
        with pytest.raises(DBAPIError), session.begin_nested():
            with grant_input_writer(
                session, f.project, uuid.UUID(f.principal.principal_id), **kwargs
            ):
                _change(session, target, "first")
        session.rollback()


def test_strict_related_loader_loads_the_batch_once_and_blocks_only_the_unreviewed_record(
    owner_engine, access_fixture, monkeypatch
):
    import pytest

    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access import branch_records
    from backend.modules.permissions.data_access.record_source import (
        RelatedLoader,
        UntrustedAccessInput,
        records_by_id,
    )

    f = access_fixture
    with Session(owner_engine) as session:
        first = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="First"
        )
        second = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Second"
        )
        child = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Child"
        )
        session.add_all([first, second, child])
        session.flush()
        blocked = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=first.id,
            to_entity_id=child.id,
            relationship_type="parent_of",
        )
        allowed = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=second.id,
            to_entity_id=child.id,
            relationship_type="parent_of",
        )
        session.add_all([blocked, allowed])
        session.flush()
        roots = records_by_id(session, f.project, AssetKind.ENTITY, [first.id, second.id])
        by_id = {str(record["id"]): record for record in roots}

        def admit(kind, records):
            return [
                record
                for record in records
                if kind != "relationship" or str(record["id"]) != str(blocked.id)
            ]

        loads: list[list[uuid.UUID]] = []
        relations = branch_records.entity_relations

        def counted(session, project_id, step, ids):
            loads.append(sorted(ids, key=str))
            return relations(session, project_id, step, ids)

        monkeypatch.setattr(branch_records, "entity_relations", counted)
        loader = RelatedLoader(session, f.project, roots, admit=admit, strict_admission=True)
        step = RelationshipStep(relationship_type="parent_of", direction="outgoing")
        assert [record["id"] for record in loader((by_id[str(second.id)],), step)] == [
            str(child.id)
        ]
        # First's unreviewed relationship never blocks Second, and it blocks
        # First every time it is asked for, not only on the first lookup.
        for _ in range(2):
            with pytest.raises(UntrustedAccessInput):
                loader((by_id[str(first.id)],), step)
        # One load answered both records of the batch.
        assert loads == [sorted([first.id, second.id], key=str)]
        session.rollback()


def test_strict_lineage_loader_blocks_only_the_record_whose_source_is_unreviewed(
    owner_engine, access_fixture, monkeypatch
):
    import pytest

    from backend.models.assets.edges import AssetEdge
    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access import branch_records
    from backend.modules.permissions.data_access.record_source import (
        RelatedLoader,
        UntrustedAccessInput,
        records_by_id,
    )

    f = access_fixture
    with Session(owner_engine) as session:
        names = ("Reviewed source", "Unreviewed source", "Reviewed output", "Unreviewed output")
        made = {
            name: Entity(
                project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name=name
            )
            for name in names
        }
        session.add_all(made.values())
        session.flush()
        for source, output in (
            ("Reviewed source", "Reviewed output"),
            ("Unreviewed source", "Unreviewed output"),
        ):
            session.add(
                AssetEdge(
                    tenant_id=f.tenant,
                    upstream_kind="entity",
                    upstream_id=made[source].id,
                    downstream_kind="entity",
                    downstream_id=made[output].id,
                    edge_type="derived_from",
                )
            )
        session.flush()
        outputs = [made["Reviewed output"].id, made["Unreviewed output"].id]
        roots = records_by_id(session, f.project, AssetKind.ENTITY, outputs)
        by_id = {str(record["id"]): record for record in roots}
        unreviewed = str(made["Unreviewed source"].id)

        def admit(kind, records):
            return [record for record in records if str(record["id"]) != unreviewed]

        loads: list[list[uuid.UUID]] = []
        relations = branch_records.lineage_relations

        def counted(session, project_id, step, kind, ids):
            loads.append(sorted(ids, key=str))
            return relations(session, project_id, step, kind, ids)

        monkeypatch.setattr(branch_records, "lineage_relations", counted)
        loader = RelatedLoader(session, f.project, roots, admit=admit, strict_admission=True)
        step = RelationshipStep(
            domain="lineage", relationship_type="derived_from", direction="incoming"
        )
        reviewed = loader((by_id[str(made["Reviewed output"].id)],), step)
        assert [record["id"] for record in reviewed] == [str(made["Reviewed source"].id)]
        for _ in range(2):
            with pytest.raises(UntrustedAccessInput):
                loader((by_id[str(made["Unreviewed output"].id)],), step)
        assert loads == [sorted(outputs, key=str)]
        session.rollback()
