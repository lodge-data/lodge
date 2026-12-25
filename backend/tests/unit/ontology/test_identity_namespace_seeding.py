from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.modules.ontology.identity_resolution import contracts_defaults


def test_global_seed_ignores_ambient_tenant_scope(
    db_session: Session,
    monkeypatch,
) -> None:
    tenant_id = uuid.uuid4()
    namespace_name = f"test_global_{uuid.uuid4().hex}"
    config = {
        "name": namespace_name,
        "display_name": "Test Global",
        "description": "Global seed scope regression.",
        "value_kind": "string",
        "aliases": (namespace_name,),
    }
    monkeypatch.setattr(contracts_defaults, "DEFAULT_IDENTITY_NAMESPACES", (config,))
    db_session.add(
        IdentityNamespace(
            tenant_id=tenant_id,
            name=namespace_name,
            display_name="Tenant Override",
            value_kind="string",
        )
    )
    db_session.flush()

    with tenant_scope(tenant_id):
        first = contracts_defaults.seed_identity_namespaces(db_session, tenant_id=None)
        second = contracts_defaults.seed_identity_namespaces(db_session, tenant_id=None)

    assert first[0].tenant_id is None
    assert second[0].id == first[0].id
    rows = list(
        db_session.exec(
            select(IdentityNamespace).where(col(IdentityNamespace.name) == namespace_name)
        )
    )
    assert {row.tenant_id for row in rows} == {None, tenant_id}


def test_tenant_seed_prefers_tenant_rows_in_one_read(
    db_session: Session,
    monkeypatch,
) -> None:
    from sqlalchemy import event

    tenant_id = uuid.uuid4()
    names = [f"test_scope_{index}_{uuid.uuid4().hex}" for index in range(3)]
    monkeypatch.setattr(
        contracts_defaults,
        "DEFAULT_IDENTITY_NAMESPACES",
        tuple(
            {
                "name": name,
                "display_name": name,
                "description": "Seed read regression.",
                "value_kind": "string",
                "aliases": (name,),
            }
            for name in names
        ),
    )
    # names[0]: tenant and global rows; names[1]: global only; names[2]: tenant only.
    for name, scope in ((names[0], None), (names[0], tenant_id), (names[1], None)):
        db_session.add(
            IdentityNamespace(tenant_id=scope, name=name, display_name=name, value_kind="string")
        )
    db_session.add(
        IdentityNamespace(tenant_id=tenant_id, name=names[2], display_name="t", value_kind="string")
    )
    db_session.flush()
    selects: list[str] = []

    def _count(_conn, _cursor, statement, *_args) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", _count)
    try:
        rows = contracts_defaults.seed_identity_namespaces(db_session, tenant_id=tenant_id)
    finally:
        event.remove(connection, "before_cursor_execute", _count)

    assert [row.name for row in rows] == names
    assert [row.tenant_id for row in rows] == [tenant_id, None, tenant_id]
    assert len(selects) == 1


def test_existing_tenant_gains_phone_namespace_on_next_seed(db_session: Session) -> None:
    tenant_id = uuid.uuid4()

    rows = contracts_defaults.seed_identity_namespaces(db_session, tenant_id=tenant_id)

    (phone,) = [row for row in rows if row.name == "phone"]
    assert phone.tenant_id in {None, tenant_id}
    assert phone.active is True
    assert phone.display_name == "Phone number"
    assert "mobile_phone" in phone.metadata_json["aliases"]
