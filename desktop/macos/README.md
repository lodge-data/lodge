# Lodge for Mac

Open Lodge and sign into Lodge Cloud with your Lodge email and password. The Mac app loads the deployed React workspace and uses its usual project permissions, upload flow, editors, and session cookies. An internet connection is required.

- Drag the empty space in the project header to move the window. The traffic lights share the first row with the workspace.
- Drop a CSV onto the Library file list to upload it and create its table.
- Choose **Window → Split Workspace** to open the current location alongside itself. Open your table on one side and a map on the other. Drag the divider to resize them.
- Click the pane you want to move, then choose **Window → Move Focused Pane to New Window**. Drag the new window to another display. Moving the pane keeps its live editor attached.
- Quit with **Command-Q** to save the open windows, sizes, split positions and project locations. **Command-W** closes the focused pane. Reopening a workspace loads the saved asset from Lodge Cloud. Save your edits before quitting.
- **File → Copy Desktop Link** creates a link that opens in Lodge for Mac. **File → Open Lodge Link…** also accepts a regular Lodge Cloud project URL. Normal HTTPS links keep their system browser behavior.

## Build on a Mac

Use macOS 14 or newer with Xcode Command Line Tools installed. From the repository root run:

```sh
desktop/macos/build.sh
open ~/Applications/Lodge.app
```

The build produces a sandboxed, ad-hoc-signed application for the machine's CPU. It uses system WebKit and requires no local server. For a second build, pass an empty output directory to the script. This is a local trial build. Distribution to other Macs requires a Developer ID signature and notarization.

## Verify

In a disposable seeded loopback project, drop a CSV named `Desktop trial.csv` into the Library and create a network workspace. Pass the table info route and the network workspace open route from that project:

```sh
xcrun swiftc -warnings-as-errors desktop/macos/{DesktopApp,WorkspaceWindow,WorkspacePane,Routes}.swift desktop/macos/tests/Smoke.swift -o /tmp/lodge-desktop-smoke
/tmp/lodge-desktop-smoke "$FRONTEND_ORIGIN/" "$TABLE_PATH" "$MAP_PATH"
```

The test opens Lodge Cloud's public sign-in screen, then signs into the local project with the seed account. It opens the imported table and network workspace, splits and detaches the live view, saves the windows, restores their selections, and verifies desktop link routing. Set `LODGE_TEST_WINDOW_DRAG=1` to include a physical pointer drag on the frontmost test window. This check requires macOS Accessibility permission for the test process.
