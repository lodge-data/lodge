"""The Finish setup route hands a pasted value to the source and never echoes or audits it."""

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.sources.docusign import CONNECT_KEY, DocuSignSource
from backend.models.connectors.configs import ConnectorConfig

SECRET = "Zx" * 21 + "q="


def _docusign(db_session, project):
    row = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="docusign",
        display_name="Contracts",
        credentials_encrypted=encrypt_credentials({}),
        config_json={},
        status="active",
    )
    db_session.add(row)
    db_session.commit()
    return row


def test_pasted_value_reaches_the_source_and_is_not_echoed(
    admin_client, db_session, project, monkeypatch
):
    row = _docusign(db_session, project)
    received = []
    monkeypatch.setattr(
        DocuSignSource,
        "apply_connection_setup",
        lambda self, connector, key, value=None: received.append((key, value)),
    )
    monkeypatch.setattr(DocuSignSource, "connection_setup", lambda self, connector: [])
    monkeypatch.setattr(DocuSignSource, "bind_runtime", lambda self, **_kwargs: None)
    response = admin_client.post(
        f"/api/connectors/{row.id}/setup", json={"key": CONNECT_KEY, "value": SECRET}
    )
    assert response.status_code == 200 and SECRET not in response.text
    assert received == [(CONNECT_KEY, SECRET)]


def test_an_oversized_value_is_refused_before_the_source_runs(admin_client, db_session, project):
    row = _docusign(db_session, project)
    response = admin_client.post(
        f"/api/connectors/{row.id}/setup", json={"key": CONNECT_KEY, "value": "A" * 513}
    )
    assert response.status_code == 422
