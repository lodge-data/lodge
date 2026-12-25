from sqlmodel import select

from backend.core.agent.run_python import session_packages
from backend.models.assets.edges import AssetEdge
from backend.tests.core.agent.test_run_python_tool import _conversation, _execute, _tool


def test_package_install_records_provenance_before_publish(
    db_session, project, admin_user, monkeypatch, tmp_path
):
    monkeypatch.setenv("LODGE_AGENT_SESSION_ROOT", str(tmp_path))

    def prepare(requirements, *, target, cancel_event):
        target.mkdir()
        (target / "example.py").write_text("value = 42\n")
        return "example==1 --hash=sha256:" + "a" * 64

    monkeypatch.setattr(session_packages, "prepare_environment", prepare)
    conversation = _conversation(db_session, project, admin_user)
    tool = _tool(db_session, project, admin_user, conversation)
    result = _execute(tool, {"action": "install_packages", "requirements": ["example==1"]})
    assert result["_provenance"]["emitted"] is True
    edge = db_session.exec(
        select(AssetEdge).where(AssetEdge.downstream_id == conversation.id)
    ).one()
    assert edge.edge_metadata["ai_provenance"]["requested"] == ["example==1"]
    assert session_packages.stage_session_packages(conversation.id, tmp_path / "staged") == [
        "example"
    ]
