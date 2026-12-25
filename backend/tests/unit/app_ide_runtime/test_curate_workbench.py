from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path("docker/app-ide/curate-workbench.py")


def _curated(tmp_path: Path) -> dict:
    """Run the real curation script over a minimal OpenVSCode tree."""

    (tmp_path / "product.json").write_text(
        json.dumps({"applicationName": "openvscode-server"}), encoding="utf-8"
    )
    workbench = tmp_path / "out/vs/code/browser/workbench"
    workbench.mkdir(parents=True)
    (workbench / "workbench.html").write_text(
        '<meta id="vscode-workbench-web-configuration" data-settings="{}">\n'
        '<meta id="vscode-workbench-auth-session" data-settings="">',
        encoding="utf-8",
    )
    (workbench / "workbench.css").write_text(
        ".monaco-workbench { display: block; }", encoding="utf-8"
    )
    subprocess.run([sys.executable, str(SCRIPT), str(tmp_path)], check=True)
    return {
        "settings": json.loads((tmp_path / "product.json").read_text())[
            "configurationDefaults"
        ],
        "css": (workbench / "workbench.css").read_text(encoding="utf-8"),
    }


def test_curated_workbench_removes_services_and_applies_lodge_policy(tmp_path: Path) -> None:
    product_path = tmp_path / "product.json"
    product_path.write_text(
        json.dumps(
            {
                "nameShort": "OpenVSCode Server",
                "nameLong": "OpenVSCode Server",
                "extensionsGallery": {"serviceUrl": "https://open-vsx.org"},
                "extensionRecommendations": {"publisher.extension": {}},
                "defaultChatAgent": {"extensionId": "GitHub.copilot"},
                "trustedExtensionAuthAccess": {"github": ["GitHub.copilot-chat"]},
                "reportIssueUrl": "https://example.test/issues",
                "sendASmile": {"reportIssueUrl": "https://example.test/issues"},
                "linkProtectionTrustedDomains": ["https://open-vsx.org"],
                "applicationName": "openvscode-server",
            }
        ),
        encoding="utf-8",
    )
    workbench = tmp_path / "out/vs/code/browser/workbench"
    workbench.mkdir(parents=True)
    html_path = workbench / "workbench.html"
    html_path.write_text(
        '<meta id="vscode-workbench-web-configuration" data-settings="{}">\n'
        '<meta id="vscode-workbench-auth-session" data-settings="">',
        encoding="utf-8",
    )
    css_path = workbench / "workbench.css"
    css_path.write_text(".monaco-workbench { display: block; }", encoding="utf-8")

    subprocess.run([sys.executable, str(SCRIPT), str(tmp_path)], check=True)

    product = json.loads(product_path.read_text(encoding="utf-8"))
    assert product["nameShort"] == "Lodge App Editor"
    assert product["nameLong"] == "Lodge App Editor"
    assert product["linkProtectionTrustedDomains"] == []
    assert product["applicationName"] == "openvscode-server"
    assert product["configurationDefaults"]["window.autoDetectColorScheme"] is True
    assert product["configurationDefaults"]["chat.disableAIFeatures"] is True
    for removed in (
        "defaultChatAgent",
        "extensionRecommendations",
        "extensionsGallery",
        "reportIssueUrl",
        "sendASmile",
        "trustedExtensionAuthAccess",
    ):
        assert removed not in product

    html = html_path.read_text(encoding="utf-8")
    assert "Lodge app-editor product policy" in html
    assert 'nameShort: "Lodge App Editor"' in html
    assert "extensionsGallery: null" in html
    assert "defaultChatAgent: null" not in html
    assert '"workbench.startupEditor":"none"' in html
    assert 'rel="icon"' not in html
    assert 'rel="manifest"' not in html
    assert html.index("Lodge app-editor product policy") < html.index(
        "vscode-workbench-auth-session"
    )

    css = css_path.read_text(encoding="utf-8")
    assert ".codicon-extensions-view-icon" in css
    assert ".codicon-accounts-view-bar-icon" in css
    assert ".part.auxiliarybar" in css
    assert "#status\\.host" in css


def test_curation_runs_diagnostics_the_scaffolded_session_can_support(
    tmp_path: Path,
) -> None:
    """Validation is on because the session carries the context it needs.

    ``ide_editor_support`` materializes a tsconfig and ambient declarations for
    the app's pinned dependencies, so the service resolves 'react' and
    '@lodge/sdk' and knows JSX is in use. What it reports is what the build
    would reject. Suggestion diagnostics are a noisier class and stay off.
    """

    settings = _curated(tmp_path)["settings"]

    assert settings["typescript.validate.enable"] is True
    assert settings["javascript.validate.enable"] is True
    assert settings["typescript.suggestionActions.enabled"] is False
    assert settings["javascript.suggestionActions.enabled"] is False
    assert settings["editor.lightbulb.enabled"] == "off"


def test_curation_hides_surfaces_with_nothing_behind_them(tmp_path: Path) -> None:
    curated = _curated(tmp_path)
    settings = curated["settings"]

    # No git checkout, no debug adapter, no task runner.
    assert settings["git.enabled"] is False
    assert settings["debug.toolBarLocation"] == "hidden"
    assert settings["task.autoDetect"] == "off"

    for hidden in (
        ".codicon-source-control-view-icon",
        ".codicon-run-view-icon",
        ".part.panel",
        "Timeline",
    ):
        assert hidden in curated["css"]
    # Outline navigates the open file and stays reachable.
    assert 'aria-label*="Outline"' not in curated["css"]
