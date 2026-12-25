"""Project raster overlays: publishing, who may see them, and public apps.

An overlay discloses its file's pixels and, when bound, a statement about an
entity, so every read follows both: a reader who may not read the file or
the entity is told the overlay does not exist, signed in or through a
published app (where the entity must also be released for ``embed``).
"""

from __future__ import annotations

import io
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlmodel import Session, select

from backend.config import settings
from backend.core.auth.tokens import issue_token_pair
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.geo_raster_overlays import GeoRasterOverlay
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.raster_overlay_image import rendition_cache
from backend.modules.permissions.members import add_member
from backend.modules.project_branches.service import create_project_branch
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import (
    define_dimension,
    restrict_operation,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

BOUNDS = [-77.62, 37.05, -77.58, 37.08]
LEGEND = {
    "title": "Modelled noise (dBA)",
    "stops": [
        {"color": "#fde725", "label": "45-50"},
        {"color": "#21918c", "label": "50-55"},
        {"color": "#440154cc", "label": "55+"},
    ],
}


@pytest.fixture(autouse=True)
def _fresh_renditions():
    rendition_cache.clear()
    yield
    rendition_cache.clear()


def _png(width: int = 8, height: int = 6, color=(200, 30, 30, 160)) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(out, format="PNG")
    return out.getvalue()


def _settings(**overrides) -> dict:
    return {"label": "Noise contours", "bounds": BOUNDS, "legend": LEGEND, **overrides}


def _base(project: Project) -> str:
    return f"/api/network/geo/overlays/{project.id}"


def _upload(
    client: TestClient,
    project: Project,
    key: str = "noise",
    *,
    data: bytes | None = None,
    filename: str = "noise.png",
    content_type: str = "image/png",
    headers: dict[str, str] | None = None,
    **settings_overrides,
):
    return client.post(
        f"{_base(project)}/{key}/upload",
        files={"image": (filename, data if data is not None else _png(), content_type)},
        data={"settings": json.dumps(_settings(**settings_overrides))},
        headers=headers or {},
    )


def _catalogue(client: TestClient, project: Project) -> dict[str, dict]:
    response = client.get(_base(project))
    assert response.status_code == 200, response.text
    return {overlay["id"]: overlay for overlay in response.json()["overlays"]}


def _member(session: Session, project: Project, role: str, tenant_id=DEFAULT_TEST_TENANT_ID):
    user = User(
        id=uuid.uuid4(),
        email=f"{role}-{uuid.uuid4().hex[:8]}@test.local",
        display_name=role,
        hashed_password="x",
        is_active=True,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.flush()
    add_member(session, project_id=project.id, user_id=user.id, role=role)
    session.commit()
    return {"Authorization": f"Bearer {issue_token_pair(user).access_token}"}


def _entity(session: Session, project: Project, name: str = "Haven Oak campus") -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="Site",
        canonical_name=name,
        properties={},
    )
    session.add(entity)
    session.commit()
    return entity


def test_upload_publishes_an_overlay_the_pane_lists_and_draws(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    site = _entity(db_session, project)
    published = _upload(admin_client, project, entity_id=str(site.id), opacity=0.6, draw_order=-5)
    assert published.status_code == 200, published.text
    body = published.json()
    assert body["kind"] == "image"
    assert body["bounds"] == BOUNDS
    assert body["opacity"] == 0.6 and body["draw_order"] == -5
    assert body["legend"] == LEGEND
    assert body["entity_id"] == str(site.id)

    listed = _catalogue(admin_client, project)["noise"]
    assert listed == body
    image = admin_client.get(f"{_base(project)}/{listed['image_url']}")
    assert image.status_code == 200, image.text
    assert image.headers["content-type"] == "image/png"
    assert "immutable" in image.headers["cache-control"]
    assert Image.open(io.BytesIO(image.content)).size == (8, 6)

    # Only the current rendition is served.
    stale = listed["image_url"].rsplit("/", 1)[0] + "/0-0-0.png"
    assert admin_client.get(f"{_base(project)}/{stale}").status_code == 404

    file_id = db_session.exec(
        select(GeoRasterOverlay.source_file_id).where(GeoRasterOverlay.key == "noise")
    ).one()
    stored = db_session.get(FileAsset, file_id)
    assert stored is not None
    assert stored.content_type == "image/png"
    assert (stored.extra_metadata or {}).get("source") == "geo_raster_overlay"


def test_publishing_an_existing_key_replaces_it_in_place(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    first = _upload(admin_client, project).json()
    replacement = _upload(
        admin_client, project, data=_png(16, 4, (0, 0, 255, 255)), label="Noise, re-run"
    ).json()
    assert replacement["image_url"] != first["image_url"]
    assert replacement["label"] == "Noise, re-run"
    rows = db_session.exec(
        select(GeoRasterOverlay).where(GeoRasterOverlay.project_id == project.id)
    ).all()
    assert len(rows) == 1
    image = admin_client.get(f"{_base(project)}/{replacement['image_url']}")
    assert Image.open(io.BytesIO(image.content)).size == (16, 4)
    assert admin_client.get(f"{_base(project)}/{first['image_url']}").status_code == 404


def test_put_publishes_an_existing_project_file(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    uploaded = admin_client.post(
        f"/api/projects/{project.id}/files/upload",
        files={"file": ("hillshade.webp", _webp(), "image/webp")},
    )
    assert uploaded.status_code == 200, uploaded.text
    file_id = uploaded.json()["id"]
    put = admin_client.put(
        f"{_base(project)}/hillshade",
        json={"file_id": file_id, **_settings(label="Hillshade", legend=None, draw_order=-10)},
    )
    assert put.status_code == 200, put.text
    assert put.json()["legend"] is None
    assert _catalogue(admin_client, project)["hillshade"]["draw_order"] == -10

    gone = admin_client.delete(f"{_base(project)}/hillshade")
    assert gone.status_code == 204, gone.text
    assert "hillshade" not in _catalogue(admin_client, project)
    # The image stays a project file.
    assert db_session.get(FileAsset, uuid.UUID(file_id)) is not None


def _webp() -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (4, 4), (10, 200, 10, 255)).save(out, format="WEBP")
    return out.getvalue()


def test_upload_refuses_bytes_that_are_not_a_png_or_webp(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    refused = _upload(admin_client, project, data=b"%PDF-1.7 not an image")
    assert refused.status_code == 422, refused.text
    assert "readable PNG or WebP" in refused.text
    stored = db_session.exec(select(FileAsset).where(FileAsset.project_id == project.id)).all()
    assert stored == [], "a refused upload stores no file"


def test_upload_refuses_a_jpeg_an_oversized_image_and_an_oversized_body(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    jpeg = io.BytesIO()
    Image.new("RGB", (4, 4)).save(jpeg, format="JPEG")
    assert _upload(admin_client, project, data=jpeg.getvalue()).status_code == 422

    too_wide = _upload(admin_client, project, data=_png(8193, 1))
    assert too_wide.status_code == 422
    assert "8192 pixels on a side" in too_wide.text

    monkeypatch.setattr(settings, "max_upload_bytes", 64)
    assert _upload(admin_client, project).status_code == 413


@pytest.mark.parametrize(
    ("key", "overrides"),
    [
        ("Bad Key", {}),
        ("noise", {"bounds": [-77.58, 37.05, -77.62, 37.08]}),
        ("noise", {"bounds": [170.0, 37.0, 190.0, 38.0]}),
        ("noise", {"bounds": [-77.6, 84.0, -77.5, 89.0]}),
        ("noise", {"opacity": 1.5}),
        ("noise", {"draw_order": 5000}),
        ("noise", {"legend": {"stops": [{"color": "red", "label": "x"}]}}),
        ("noise", {"legend": {"stops": []}}),
    ],
)
def test_upload_refuses_invalid_settings(
    admin_client: TestClient, project: Project, key: str, overrides: dict
) -> None:
    assert _upload(admin_client, project, key, **overrides).status_code == 422


def test_a_project_key_may_not_take_a_deployment_overlay_id(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(settings.geo_overlays, "radar", "rainviewer")
    refused = _upload(admin_client, project, "radar")
    assert refused.status_code == 422
    assert "deployment overlay" in refused.text


def test_a_viewer_reads_overlays_but_cannot_publish_or_remove_them(
    admin_client: TestClient, client: TestClient, db_session: Session, project: Project
) -> None:
    published = _upload(admin_client, project).json()
    viewer = _member(db_session, project, "viewer")
    # ``admin_client`` is this same client; requests below carry their own token.
    admin = {"Authorization": client.headers.pop("Authorization")}

    listed = client.get(_base(project), headers=viewer)
    assert listed.status_code == 200, listed.text
    assert [overlay["id"] for overlay in listed.json()["overlays"]] == ["noise"]
    assert (
        client.get(f"{_base(project)}/{published['image_url']}", headers=viewer).status_code == 200
    )

    # Refused before anything is written; a viewer lacks the write capability.
    assert _upload(client, project, "other", headers=viewer).status_code in (403, 404)
    assert client.delete(f"{_base(project)}/noise", headers=viewer).status_code in (403, 404)
    file_id = db_session.exec(select(GeoRasterOverlay.source_file_id)).one()
    put = client.put(
        f"{_base(project)}/noise",
        json={"file_id": str(file_id), **_settings()},
        headers=viewer,
    )
    assert put.status_code in (403, 404)
    still = client.get(_base(project), headers=admin).json()["overlays"]
    assert [overlay["id"] for overlay in still] == ["noise"]


def test_a_non_member_and_another_tenant_cannot_reach_a_project_overlay(
    admin_client: TestClient,
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    provisioned_tenant,
) -> None:
    published = _upload(admin_client, project).json()
    file_id = db_session.exec(select(GeoRasterOverlay.source_file_id)).one()
    client.headers.pop("Authorization", None)

    other_project = Project(
        id=uuid.uuid4(), tenant_id=DEFAULT_TEST_TENANT_ID, name="Elsewhere", owner_id=admin_user.id
    )
    db_session.add(other_project)
    db_session.commit()
    outsider = _member(db_session, other_project, "editor")
    for path in (_base(project), f"{_base(project)}/{published['image_url']}"):
        assert client.get(path, headers=outsider).status_code in (403, 404)

    # An editor of another project cannot publish this project's file there.
    put = client.put(
        f"{_base(other_project)}/stolen",
        json={"file_id": str(file_id), **_settings()},
        headers=outsider,
    )
    assert put.status_code == 404, put.text

    foreign_project = Project(
        id=uuid.uuid4(), tenant_id=provisioned_tenant.id, name="Foreign", owner_id=admin_user.id
    )
    db_session.add(foreign_project)
    db_session.commit()
    foreigner = _member(db_session, foreign_project, "editor", tenant_id=provisioned_tenant.id)
    project_id, image_url = project.id, published["image_url"]
    db_session.expunge_all()
    assert (
        client.get(f"/api/network/geo/overlays/{project_id}", headers=foreigner).status_code == 404
    )
    assert (
        client.get(
            f"/api/network/geo/overlays/{project_id}/{image_url}", headers=foreigner
        ).status_code
        == 404
    )
    refused = client.post(
        f"/api/network/geo/overlays/{project_id}/noise/upload",
        files={"image": ("x.png", _png(), "image/png")},
        data={"settings": json.dumps(_settings())},
        headers=foreigner,
    )
    assert refused.status_code == 404


def test_a_restricted_file_or_entity_withholds_the_overlay(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    site = _entity(db_session, project)
    published = _upload(admin_client, project, entity_id=str(site.id)).json()
    file_id = db_session.exec(select(GeoRasterOverlay.source_file_id)).one()
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "files", file_id, "staff")
    db_session.commit()
    assert "noise" not in _catalogue(admin_client, project)
    assert admin_client.get(f"{_base(project)}/{published['image_url']}").status_code == 404
    # A hidden overlay is not one a caller learns exists by deleting it.
    assert admin_client.delete(f"{_base(project)}/noise").status_code == 404

    second = _entity(db_session, project, "Second site")
    other = _upload(admin_client, project, "flood", entity_id=str(second.id)).json()
    assert "flood" in _catalogue(admin_client, project)
    restrict_record(db_session, defined, "entities", second.id, "staff")
    db_session.commit()
    assert "flood" not in _catalogue(admin_client, project)
    assert admin_client.get(f"{_base(project)}/{other['image_url']}").status_code == 404


def test_binding_to_an_unknown_entity_is_refused_before_any_file_is_written(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    refused = _upload(admin_client, project, entity_id=str(uuid.uuid4()))
    assert refused.status_code == 404
    assert db_session.exec(select(FileAsset).where(FileAsset.project_id == project.id)).all() == []


def test_a_branch_cannot_publish_overlays(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    branch = create_project_branch(
        db_session, project=project, name=f"overlay-{uuid.uuid4().hex[:6]}", actor_id=admin_user.id
    )
    db_session.commit()
    refused = _upload(admin_client, project, headers={"X-Lodge-Branch-Id": str(branch.id)})
    assert refused.status_code == 409, refused.text
    assert "Main" in refused.text
    assert db_session.exec(select(FileAsset).where(FileAsset.project_id == project.id)).all() == []


def test_a_published_app_serves_released_overlays_only(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    released = _entity(db_session, project, "Released site")
    internal = _entity(db_session, project, "Internal site")
    open_overlay = _upload(publisher, project, "noise", entity_id=str(released.id)).json()
    held = _upload(publisher, project, "internal", entity_id=str(internal.id)).json()
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", internal.id, "embed", "public")
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    public = f"/api/public-apps/{token}"

    catalogue = visitor.get(f"{public}/network/geo/overlays")
    assert catalogue.status_code == 200, catalogue.text
    ids = [overlay["id"] for overlay in catalogue.json()["overlays"]]
    assert ids == ["noise"]

    def public_image(image_url: str) -> str:
        # A public path names no project: the publication pins its own.
        return f"{public}/network/geo/overlays/{image_url}"

    served = visitor.get(public_image(open_overlay["image_url"]))
    assert served.status_code == 200, served.text
    assert served.headers["content-type"] == "image/png"
    assert visitor.get(public_image(held["image_url"])).status_code == 404
    # Signed in, the internal overlay is still there.
    assert "internal" in _catalogue(publisher, project)


def test_a_function_file_output_publishes_and_replaces_its_overlay(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import base64
    from types import SimpleNamespace

    from backend.modules.managed_pipelines import function_geo_overlay
    from backend.modules.managed_pipelines.function_materialize import _materialize_file_output

    # The run acts for the project's admin; the bound entity is checked under
    # that person's access through the real governed reader.
    monkeypatch.setattr(function_geo_overlay, "run_person", lambda *_args: admin_user.id)

    site = _entity(db_session, project)
    function = SimpleNamespace(id=uuid.uuid4(), name="Acoustic screen", created_by=admin_user.id)
    node = SimpleNamespace(node_type="function")

    def run(image: bytes) -> dict:
        run_node = SimpleNamespace(
            id=uuid.uuid4(), run_id=uuid.uuid4(), definition_id=uuid.uuid4(), node_key="screen"
        )
        output = {
            "asset_kind": "file",
            "filename": "noise.png",
            "content_type": "image/png",
            "content_base64": base64.b64encode(image).decode(),
            "geo_overlay": {
                "key": "noise",
                **_settings(entity_id=str(site.id), draw_order=20),
            },
        }
        materialized = _materialize_file_output(
            db_session, project, function, node, run_node, output, index=0
        )
        db_session.commit()
        return materialized

    first = run(_png(8, 6))
    listed = _catalogue(admin_client, project)["noise"]
    assert listed["draw_order"] == 20 and listed["entity_id"] == str(site.id)
    source = db_session.exec(select(GeoRasterOverlay.source_file_id)).one()
    assert str(source) == first["asset_id"]

    second = run(_png(12, 3))
    rows = db_session.exec(select(GeoRasterOverlay)).all()
    assert len(rows) == 1 and str(rows[0].source_file_id) == second["asset_id"]
    image = admin_client.get(
        f"{_base(project)}/{_catalogue(admin_client, project)['noise']['image_url']}"
    )
    assert Image.open(io.BytesIO(image.content)).size == (12, 3)

    # A declared overlay whose bytes are not an image fails the output.
    from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

    with pytest.raises(ManagedPipelineValidationError, match="geo_overlay"):
        run(b"not an image at all")

    # The run acts for a person who cannot see the site (not a member):
    # binding the overlay to it is refused, as the HTTP route refuses it.
    outsider = User(
        id=uuid.uuid4(),
        email=f"outsider-{uuid.uuid4().hex[:8]}@test.local",
        display_name="outsider",
        hashed_password="x",
        is_active=True,
        tenant_id=DEFAULT_TEST_TENANT_ID,
    )
    db_session.add(outsider)
    db_session.commit()
    monkeypatch.setattr(function_geo_overlay, "run_person", lambda *_args: outsider.id)
    with pytest.raises(ManagedPipelineValidationError, match="Entity not found"):
        run(_png(4, 4))


def _editor_key(session: Session, project: Project, scopes: list[str]) -> dict[str, str]:
    from backend.modules.api_keys.service import issue_api_key

    owner = User(
        id=uuid.uuid4(),
        email=f"loader-{uuid.uuid4().hex[:8]}@test.local",
        display_name="loader",
        hashed_password="x",
        is_active=True,
        tenant_id=project.tenant_id,
    )
    session.add(owner)
    session.flush()
    add_member(session, project_id=project.id, user_id=owner.id, role="editor")
    issued = issue_api_key(
        session,
        name=f"loader-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        scopes=scopes,
        project_ids=[project.id],
    )
    session.commit()
    return {"Authorization": f"Bearer {issued.plaintext}"}


def test_an_api_key_publishes_an_overlay_with_entity_and_document_write(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    site = _entity(db_session, project)
    key = _editor_key(db_session, project, ["read:entities", "write:entities", "write:documents"])
    published = _upload(admin_client, project, "terrain", headers=key, entity_id=str(site.id))
    assert published.status_code == 200, published.text
    assert published.json()["entity_id"] == str(site.id)

    listed = admin_client.get(_base(project), headers=key)
    assert listed.status_code == 200, listed.text
    assert [overlay["id"] for overlay in listed.json()["overlays"]] == ["terrain"]

    removed = admin_client.delete(f"{_base(project)}/terrain", headers=key)
    assert removed.status_code == 204, removed.text


def test_an_api_key_without_write_scopes_cannot_publish_an_overlay(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    key = _editor_key(db_session, project, ["read:entities", "write:entities"])
    refused = _upload(admin_client, project, "terrain", headers=key)
    assert refused.status_code == 403, refused.text
    assert "write:documents" in refused.json()["detail"]
    assert admin_client.get(_base(project), headers=key).json()["overlays"] == []


def test_an_api_key_publishes_an_existing_file_only_if_it_may_read_documents(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    uploaded = admin_client.post(
        f"/api/projects/{project.id}/files/upload",
        files={"file": ("plan.png", _png(), "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text
    body = {"file_id": uploaded.json()["id"], **_settings(label="Plan sheet")}

    blind = _editor_key(db_session, project, ["write:entities", "write:documents"])
    refused = admin_client.put(f"{_base(project)}/plan", json=body, headers=blind)
    assert refused.status_code == 403, refused.text
    assert "read:documents" in refused.json()["detail"]

    reader = _editor_key(db_session, project, ["read:documents", "write:entities"])
    put = admin_client.put(f"{_base(project)}/plan", json=body, headers=reader)
    assert put.status_code == 200, put.text
    assert "plan" in _catalogue(admin_client, project)
