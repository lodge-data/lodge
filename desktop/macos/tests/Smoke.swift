import AppKit
import WebKit

// Run against a seeded, disposable loopback deployment with a table and a map.
// Also exercises the production log-in page without authenticating to it.
@main @MainActor
enum Smoke {
  struct Failure: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
  }
  static func check(_ pass: Bool, _ message: String) throws {
    if !pass { throw Failure(message) }
  }
  static func until(_ label: String, _ predicate: () async throws -> Bool) async throws {
    let end = Date().addingTimeInterval(75)
    while Date() < end {
      if try await predicate() { return }
      try await Task.sleep(nanoseconds: 150_000_000)
    }
    throw Failure("Timed out waiting for " + label)
  }
  static func main() {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    Task {
      do {
        try await exercise()
        print("Desktop smoke passed")
        exit(0)
      } catch {
        FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
        exit(1)
      }
    }
    app.run()
  }
  static func exercise() async throws {
    guard CommandLine.arguments.count == 4, let home = URL(string: CommandLine.arguments[1]),
      home.host == "127.0.0.1", home.path == "/"
    else {
      throw Failure("Pass the loopback frontend URL ending in /, table path and map path.")
    }
    let routes = Routes(home: home)
    let table = try checkedPath(CommandLine.arguments[2], routes)
    let map = try checkedPath(CommandLine.arguments[3], routes)
    let suite = "com.lodgeplatform.desktop.smoke." + UUID().uuidString
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }

    let cloud = Routes()
    let publicPane = WorkspacePane(routes: cloud, url: cloud.home)
    let probe = WorkspaceWindow(panes: [publicPane])
    probe.showWindow(nil)
    try await until("Lodge Cloud sign-in form") {
      try await publicPane.web.evaluateJavaScript(
        "!!document.querySelector('input[type=password]')") as? Bool == true
    }
    publicPane.dispose()
    probe.close()
    print("Cloud sign-in rendered in native WebKit")
    for string in [
      "lodge://lodgeplatform.com.evil.invalid/projects/p",
      "lodge://user@lodgeplatform.com/projects/p",
      "lodge://lodgeplatform.com/api/auth/logout",
      "lodge://lodgeplatform.com/projects/p/%2e%2e/api",
    ] {
      try check(cloud.openLink(URL(string: string)!) == nil, "Accepted an unsafe desktop link")
    }
    let link = URL(
      string: "lodge://lodgeplatform.com/projects/p/research?conversation=c&q=discard#secret")!
    try check(cloud.openLink(link)?.query == "conversation=c", "Persisted a one-shot argument")

    let desktop = DesktopApp(routes: routes, defaults: defaults)
    desktop.newWindow()
    let first = desktop.windows[0]
    let left = first.panes[0]
    try await until("local sign-in or an existing test session") {
      let signedIn = left.web.url?.path.hasPrefix("/projects/") == true
      if signedIn { return true }
      return try await left.web.evaluateJavaScript(
        "!!document.querySelector('input[type=password]')") as? Bool == true
    }
    if left.web.url?.path == "/login" {
      let status = try await left.web.callAsyncJavaScript(
        """
        const response = await fetch('/api/auth/login', {method:'POST',
            headers:{'Content-Type':'application/json'},body:JSON.stringify({email:'admin@lodge.local',password:'admin'})});
        return response.status;
        """, arguments: [:], in: nil, contentWorld: .page)
      try check(status as? Int == 200, "Seeded sign-in failed")
    }
    left.load(table)
    try await until("imported table") {
      try await left.web.evaluateJavaScript("document.body.innerText.includes('Desktop trial.csv')")
        as? Bool == true
    }
    guard let frame = first.window, let content = frame.contentView else {
      throw Failure("Missing native window")
    }
    try check(
      frame.titleVisibility == .hidden && abs(frame.frame.height - content.frame.height) < 1,
      "A separate title bar is taking workspace height")
    try await until("integrated window controls") {
      try await left.web.evaluateJavaScript(
        """
        document.documentElement.hasAttribute('data-lodge-window-controls') &&
        !!document.querySelector('#lodge-window-inset')
        """) as? Bool == true
    }
    let originalFrame = frame.frame
    frame.setContentSize(NSSize(width: 540, height: 440))
    try await until("narrow header controls clear the traffic lights") {
      try await left.web.evaluateJavaScript(
        """
        (() => {
          const toggle = document.querySelector('aside.bg-sidebar > :first-child button');
          const project = document.querySelector('header:has(~ main#main-content) > :first-child');
          if (!project) return false;
          const clear = element => {
            const rect = element.getBoundingClientRect();
            return Math.round(rect.left) >= 78 || Math.round(rect.top) >= 26;
          };
          return (!toggle || clear(toggle)) && clear(project);
        })()
        """) as? Bool == true
    }
    frame.setFrame(originalFrame, display: true)
    if ProcessInfo.processInfo.environment["LODGE_TEST_WINDOW_DRAG"] == "1" {
      try await verifyHeaderDrag(frame, pane: left)
    }
    first.onSplit?()
    try check(first.panes.count == 2, "Split did not create a second native pane")
    let right = first.panes[1]
    try check(
      left.showsWindowControls && !right.showsWindowControls, "Second pane reserved a title bar")
    right.load(map)
    try await until("map workspace mounted") {
      try await right.web.evaluateJavaScript(
        "document.querySelector('meta[name=\"lodge-workspace-location\"]')?.content.includes('workspace_kind=network') === true"
      ) as? Bool == true
    }
    first.focus(right)
    first.setDivider(0.38)
    let split = first.saved
    try check(split.focus == 1 && abs(split.divider - 0.38) < 0.03, "Lost split position or focus")
    first.onDetach?()
    try check(
      desktop.windows.count == 2 && desktop.windows.last?.panes.first === right,
      "Detaching replaced the live map")
    try check(right.showsWindowControls, "Detached pane did not reserve its window controls")
    let locations = desktop.windows.map { $0.saved.locations }
    desktop.save()
    desktop.windows.forEach { $0.close() }
    desktop.restore()
    try check(desktop.windows.count == 2, "Restore lost a window")
    for expected in locations {
      try check(
        desktop.windows.contains { $0.saved.locations == expected },
        "Restore lost a workspace location")
    }
    let reopened = desktop.windows.first {
      $0.panes.first?.resumeURL.absoluteString.contains("workspace_kind=network") == true
    }!
    let restored = reopened.panes[0]
    try await until("map selection after reopening") {
      try await restored.web.evaluateJavaScript(
        "document.querySelector('meta[name=\"lodge-workspace-location\"]')?.content.includes('workspace_kind=network') === true"
      ) as? Bool == true
    }
    try await verifySidebarHeader(restored)
    guard let link = routes.desktopLink(restored.resumeURL), let target = routes.openLink(link)
    else { throw Failure("Desktop link failed") }
    desktop.openLocation(target)
    try check(desktop.windows.count == 2, "Opening a link duplicated an existing pane")
    desktop.windows.forEach { $0.close() }
  }

  static func verifySidebarHeader(_ pane: WorkspacePane) async throws {
    guard let window = pane.window else { throw Failure("Missing workspace window") }
    for width in [1180, 540] {
      window.setContentSize(NSSize(width: width, height: 620))
      try await until(
        "sidebar and native window controls share one header at width " + String(width)
      ) {
        try await pane.web.evaluateJavaScript(
          """
          (() => {
            document.querySelector('[data-tour-layer]') && [...document.querySelectorAll('button')]
              .find(b => b.textContent === 'Skip tour')?.click();
            const sidebar = document.querySelector('aside.bg-sidebar');
            const toggle = sidebar?.firstElementChild?.querySelector('button');
            const header = document.querySelector('header:has(~ main#main-content)');
            const divider = sidebar?.parentElement.nextElementSibling;
            if (!toggle || !header || !divider) return false;
            const t = toggle.getBoundingClientRect(), h = header.getBoundingClientRect();
            const hit = document.elementFromPoint(t.left+t.width/2, t.top+t.height/2);
            return (sidebar.clientWidth < 100) === (innerWidth < 600) &&
              toggle.contains(hit) && Math.round(t.left) === 78 &&
              Math.round(t.top + t.height/2) === 16 && h.height === 32 &&
              sidebar.firstElementChild.getBoundingClientRect().height === h.height &&
              getComputedStyle(sidebar.firstElementChild).backgroundColor === getComputedStyle(header).backgroundColor &&
              getComputedStyle(divider).backgroundImage.includes('linear-gradient') &&
              header.firstElementChild.getBoundingClientRect().left >= t.right;
          })()
          """) as? Bool == true
      }
    }
  }

  // Opt-in because this moves the real pointer. Only press when this process
  // owns the front window at the tested point.
  static func verifyHeaderDrag(_ window: NSWindow, pane: WorkspacePane) async throws {
    guard CGPreflightPostEventAccess() else { throw Failure("Mouse event access unavailable") }
    NSApp.activate(ignoringOtherApps: true)
    window.makeKeyAndOrderFront(nil)
    try await until("frontmost test window") { NSApp.isActive && window.isKeyWindow }
    guard
      let coords = try await pane.web.evaluateJavaScript(
        """
        (() => {
          const header = document.querySelector('header:has(~ main#main-content)');
          const r = header.getBoundingClientRect();
          const y = r.top + r.height / 2;
          for (let x = Math.floor(r.left + r.width / 2); x < r.right; x += 5) {
            if (document.elementFromPoint(x,y) === header) return [x,y];
          }
          return [];
        })()
        """) as? [Double], coords.count == 2
    else { throw Failure("No exposed header background") }
    let webPoint = NSPoint(
      x: coords[0], y: pane.web.isFlipped ? coords[1] : pane.web.bounds.height - coords[1])
    let screenPoint = window.convertPoint(toScreen: pane.web.convert(webPoint, to: nil))
    let start = CGPoint(
      x: screenPoint.x, y: (NSScreen.screens.first?.frame.height ?? 0) - screenPoint.y)
    let windows =
      CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
      as? [[String: Any]]
    let top = windows?.first { item in
      guard item[kCGWindowLayer as String] as? Int == 0,
        let bounds = item[kCGWindowBounds as String] as? NSDictionary,
        let rect = CGRect(dictionaryRepresentation: bounds)
      else { return false }
      return rect.contains(start)
    }
    guard top?[kCGWindowNumber as String] as? Int == window.windowNumber else {
      throw Failure("Another window covers the drag target")
    }
    let before = window.frame.origin
    DispatchQueue.global().async {
      func send(_ type: CGEventType, _ delta: CGFloat) {
        let location = CGPoint(x: start.x + delta, y: start.y + delta / 2)
        CGEvent(
          mouseEventSource: nil, mouseType: type, mouseCursorPosition: location, mouseButton: .left)?
          .post(tap: .cghidEventTap)
      }
      send(.mouseMoved, 0)
      send(.leftMouseDown, 0)
      Thread.sleep(forTimeInterval: 0.16)
      for step in 1...8 {
        send(.leftMouseDragged, CGFloat(step * 8))
        Thread.sleep(forTimeInterval: 0.035)
      }
      send(.leftMouseUp, 64)
    }
    try await Task.sleep(nanoseconds: 900_000_000)
    let delta = window.frame.origin.x - before.x
    try check(
      delta > 40, "Real header drag moved the window only " + String(Double(delta)) + " points")
    print("Real header drag moved the native window", delta, "points")
  }

  static func checkedPath(_ path: String, _ routes: Routes) throws -> URL {
    guard let url = URL(string: path, relativeTo: routes.home)?.absoluteURL,
      let safe = routes.location(url),
      safe.path.hasPrefix("/projects/")
    else { throw Failure("Expected a local project path") }
    return safe
  }
}
