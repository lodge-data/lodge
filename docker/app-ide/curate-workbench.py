"""Apply Lodge's pinned OpenVSCode product and workbench policy."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PRODUCT_NAME = "Lodge App Editor"
REMOVED_PRODUCT_KEYS = {
    "defaultChatAgent",
    "extensionRecommendations",
    "extensionsGallery",
    "reportIssueUrl",
    "reportMarketplaceIssueUrl",
    "requestFeatureUrl",
    "sendASmile",
    "trustedExtensionAuthAccess",
}
CURATED_SETTINGS = {
    # Validation is on because the session now carries a tsconfig and ambient
    # declarations for exactly the packages the app pins (see
    # backend/modules/app_workspaces/ide_editor_support.py). Without them the
    # service could resolve neither 'react' nor '@lodge/sdk', and every
    # semantic diagnostic was noise; with them it reports what the build would
    # actually reject -- an undeclared import, a name that does not exist.
    # Errors surface in the gutter, on hover, and as Explorer badges; the
    # problems panel stays hidden with the rest of the panel below.
    "javascript.validate.enable": True,
    "typescript.validate.enable": True,
    # Suggestion diagnostics and their lightbulb are a separate, noisier class
    # -- unused locals, "convert to template literal" -- and stay off.
    "typescript.suggestionActions.enabled": False,
    "javascript.suggestionActions.enabled": False,
    "editor.lightbulb.enabled": "off",
    # Nothing here is a git checkout: the tree is materialized per session from
    # the saved revision, and Lodge's own branch and version history is the
    # review surface. Source control would only ever report "not a repository".
    "git.enabled": False,
    "git.openRepositoryInParentFolders": "never",
    "scm.diffDecorations": "none",
    # No debug adapter, no launch configuration, and no runtime to attach to.
    # Run happens through the Lodge toolbar against the compiled preview.
    "debug.toolBarLocation": "hidden",
    "debug.showInStatusBar": "never",
    # No shell is intended in the editor container, and no task runner or
    # package manager exists for autodetect to find.
    "terminal.integrated.showExitAlert": False,
    "npm.autoDetect": "off",
    "task.autoDetect": "off",
    "typescript.tsc.autoDetect": "off",
    "chat.disableAIFeatures": True,
    "extensions.autoCheckUpdates": False,
    "extensions.autoUpdate": False,
    "extensions.ignoreRecommendations": True,
    "extensions.showRecommendationsOnlyOnDemand": True,
    "files.autoSave": "afterDelay",
    "remote.autoForwardPorts": False,
    "remote.restoreForwardedPorts": False,
    "simpleBrowser.useIntegratedBrowser": False,
    "telemetry.feedback.enabled": False,
    "telemetry.telemetryLevel": "off",
    "window.autoDetectColorScheme": True,
    "window.commandCenter": False,
    "workbench.browser.enableRemoteProxy": False,
    "workbench.browser.openLocalhostLinks": False,
    "workbench.editor.empty.hint": "hidden",
    "workbench.editor.enablePreview": False,
    "workbench.enableExperiments": False,
    "workbench.layoutControl.enabled": False,
    "workbench.navigationControl.enabled": False,
    "workbench.preferredDarkColorTheme": "Default Dark Modern",
    "workbench.preferredLightColorTheme": "Default Light Modern",
    "workbench.secondarySideBar.defaultVisibility": "hidden",
    "workbench.startupEditor": "none",
    "workbench.tips.enabled": False,
    "workbench.welcomePage.walkthroughs.openOnInstall": False,
}

CONFIGURATION_MARKER = "<!-- Lodge app-editor product policy -->"
CONFIGURATION_SCRIPT = f"""\n\t\t{CONFIGURATION_MARKER}
\t\t<script>
\t\t\tconst lodgeWorkbenchMeta = document.getElementById('vscode-workbench-web-configuration');
\t\t\tconst lodgeWorkbenchConfig = JSON.parse(lodgeWorkbenchMeta.dataset.settings);
\t\t\tlodgeWorkbenchConfig.productConfiguration = {{
\t\t\t\t...lodgeWorkbenchConfig.productConfiguration,
\t\t\t\tnameShort: {json.dumps(PRODUCT_NAME)},
\t\t\t\tnameLong: {json.dumps(PRODUCT_NAME)},
\t\t\t\textensionsGallery: null,
\t\t\t\ttrustedExtensionAuthAccess: {{}},
\t\t\t\treportIssueUrl: null,
\t\t\t\trequestFeatureUrl: null,
\t\t\t\treportMarketplaceIssueUrl: null,
\t\t\t\tsendASmile: null,
\t\t\t\tconfigurationDefaults: {json.dumps(CURATED_SETTINGS, separators=(",", ":"))},
\t\t\t}};
\t\t\tlodgeWorkbenchMeta.dataset.settings = JSON.stringify(lodgeWorkbenchConfig);
\t\t</script>"""

CURATED_CSS = r"""

/* Lodge app-editor chrome: keep coding tools, omit unavailable cloud surfaces. */
.activitybar .action-item:has(.codicon-extensions-view-icon),
.activitybar .action-item:has(.codicon-accounts-view-bar-icon),
.activitybar .action-item:has(.codicon-source-control-view-icon),
.activitybar .action-item:has(.codicon-run-view-icon),
.activitybar .action-item:has(.codicon-remote-explorer-view-icon),
.activitybar .action-item:has(.codicon-debug-alt),
.statusbar #status\.host,
.statusbar #status\.problems,
.part.auxiliarybar {
    display: none !important;
}

/* The panel hosts a terminal with no shell to reach and a debug console with
   no session. It also hosts the problems list, which is a real loss now that
   diagnostics run -- but the gutter, hover cards, Explorer badges and F8 all
   reach the same diagnostics without exposing two dead views. */
.part.panel {
    display: none !important;
}

/* Timeline is backed by the git provider this image disables, so it renders
   an empty section under every file. Outline stays: it navigates the file. */
.pane[aria-label*="Timeline" i] {
    display: none !important;
}
"""


def curate_product(path: Path) -> None:
    product = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(product, dict):
        raise ValueError("OpenVSCode product configuration must be an object")
    for key in REMOVED_PRODUCT_KEYS:
        product.pop(key, None)
    product["nameShort"] = PRODUCT_NAME
    product["nameLong"] = PRODUCT_NAME
    product["linkProtectionTrustedDomains"] = []
    product["configurationDefaults"] = CURATED_SETTINGS
    path.write_text(json.dumps(product, indent="\t") + "\n", encoding="utf-8")


def curate_workbench_html(path: Path) -> None:
    html = path.read_text(encoding="utf-8")
    if CONFIGURATION_MARKER in html:
        raise ValueError("Lodge workbench policy is already installed")
    anchor = '<meta id="vscode-workbench-auth-session"'
    if anchor not in html:
        raise ValueError("OpenVSCode workbench configuration anchor is missing")
    html = html.replace(anchor, CONFIGURATION_SCRIPT + "\n\n\t\t" + anchor, 1)
    html = "\n".join(
        line
        for line in html.splitlines()
        if 'rel="icon"' not in line and 'rel="manifest"' not in line
    ) + "\n"
    path.write_text(html, encoding="utf-8")


def curate_workbench_css(path: Path) -> None:
    css = path.read_text(encoding="utf-8")
    if "Lodge app-editor chrome" in css:
        raise ValueError("Lodge workbench chrome policy is already installed")
    path.write_text(css + CURATED_CSS, encoding="utf-8")


def main(root: Path) -> None:
    workbench = root / "out/vs/code/browser/workbench"
    curate_product(root / "product.json")
    curate_workbench_html(workbench / "workbench.html")
    curate_workbench_css(workbench / "workbench.css")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: curate-workbench.py <openvscode-root>")
    main(Path(sys.argv[1]))
