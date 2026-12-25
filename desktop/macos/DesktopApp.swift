import AppKit

@MainActor
final class DesktopApp: NSObject, NSApplicationDelegate, NSMenuItemValidation {
  let routes: Routes
  let defaults: UserDefaults
  var windows: [WorkspaceWindow] = []
  private var ready = false
  private var pending: [URL] = []
  var current: WorkspaceWindow? {
    NSApp.keyWindow?.windowController as? WorkspaceWindow ?? windows.last
  }
  init(routes: Routes = Routes(), defaults: UserDefaults = .standard) {
    self.routes = routes
    self.defaults = defaults
  }
  func applicationWillFinishLaunching(_ notification: Notification) { setupMenus() }
  func applicationDidFinishLaunching(_ notification: Notification) {
    restore()
    ready = true
    for url in pending { openLocation(url) }
    pending.removeAll()
    if windows.isEmpty { newWindow() }
    NSApp.activate(ignoringOtherApps: true)
  }
  func application(_ application: NSApplication, open urls: [URL]) {
    for url in urls {
      guard let link = routes.openLink(url) else { continue }
      if ready { openLocation(link) } else { pending.append(link) }
    }
  }
  func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool
  {
    if windows.isEmpty { newWindow() }
    return true
  }
  func applicationWillTerminate(_ notification: Notification) { save() }

  func save() {
    let ordered = NSApp.orderedWindows.compactMap { $0.windowController as? WorkspaceWindow }
    let hidden = windows.filter { item in !ordered.contains { $0 === item } }
    do {
      defaults.set(try JSONEncoder().encode((ordered + hidden).map(\.saved)), forKey: "windows")
    } catch { NSApp.presentError(error) }
  }
  func restore() {
    guard let data = defaults.data(forKey: "windows") else { return }
    do {
      for saved in try JSONDecoder().decode([SavedWindow].self, from: data).reversed() {
        let urls = saved.locations.compactMap { routes.location($0) }
        guard (1...2).contains(urls.count) else { continue }
        show(panes: urls.map(makePane), saved: saved)
      }
    } catch { NSLog("Could not read saved Lodge window layout: %@", error.localizedDescription) }
  }
  func makePane(_ url: URL) -> WorkspacePane {
    let pane = WorkspacePane(routes: routes, url: url)
    pane.openWindow = { [weak self] url in self?.openNewWindow(url) }
    return pane
  }
  func show(panes: [WorkspacePane], saved: SavedWindow? = nil) {
    let controller = WorkspaceWindow(panes: panes, saved: saved)
    controller.onSplit = { [weak self, weak controller] in
      guard let self, let controller, controller.panes.count == 1, let pane = controller.active
      else { return }
      controller.add(self.makePane(pane.resumeURL))
    }
    controller.onDetach = { [weak self, weak controller] in
      guard let self, let controller, controller.panes.count == 2, let pane = controller.active
      else { return }
      controller.remove(pane)
      self.show(panes: [pane])
    }
    controller.onClose = { [weak self, weak controller] in
      guard let self, let controller else { return }
      controller.panes.forEach { $0.dispose() }
      self.windows.removeAll { $0 === controller }
    }
    if saved == nil, let previous = current?.window {
      controller.window?.cascadeTopLeft(
        from: NSPoint(x: previous.frame.minX + 22, y: previous.frame.maxY - 22))
    }
    windows.append(controller)
    controller.showWindow(nil)
    controller.window?.makeKeyAndOrderFront(nil)
  }

  func openLocation(_ url: URL) {
    for controller in windows {
      if let pane = controller.panes.first(where: { $0.resumeURL == url }) {
        controller.window?.makeKeyAndOrderFront(nil)
        controller.focus(pane)
        return
      }
    }
    openNewWindow(url)
  }
  private func openNewWindow(_ url: URL) { show(panes: [makePane(url)]) }
  @objc func newWindow() { openNewWindow(routes.home) }
  @objc func splitWorkspace() { current?.onSplit?() }
  @objc func detach() { current?.onDetach?() }
  @objc func closePane() {
    guard let current, let active = current.active else { return }
    if current.panes.count == 1 {
      current.close()
    } else {
      current.remove(active)
      active.dispose()
    }
  }
  @objc func reloadPane() {
    guard let pane = current?.active else { return }
    if pane.web.isHidden { pane.reconnect() } else { pane.web.reload() }
  }
  @objc func back() { current?.active?.web.goBack() }
  @objc func forward() { current?.active?.web.goForward() }
  @objc func copyLink() {
    guard let active = current?.active, let url = routes.desktopLink(active.resumeURL) else {
      return
    }
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(url.absoluteString, forType: .string)
  }
  @objc func pasteLink() {
    let alert = NSAlert()
    alert.messageText = "Open a Lodge link"
    let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 420, height: 24))
    field.placeholderString = "Paste a Lodge project or workspace link"
    alert.accessoryView = field
    alert.addButton(withTitle: "Open")
    alert.addButton(withTitle: "Cancel")
    alert.window.initialFirstResponder = field
    guard alert.runModal() == .alertFirstButtonReturn else { return }
    if let input = URL(string: field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)),
      let url = routes.openLink(input)
    {
      openLocation(url)
    } else {
      let error = NSAlert()
      error.messageText = "Use a Lodge Cloud project or workspace link."
      error.runModal()
    }
  }
  func validateMenuItem(_ item: NSMenuItem) -> Bool {
    switch item.action {
    case #selector(splitWorkspace): return current?.panes.count == 1
    case #selector(detach): return current?.panes.count == 2
    case #selector(back): return current?.active?.web.canGoBack == true
    case #selector(forward): return current?.active?.web.canGoForward == true
    case #selector(closePane), #selector(copyLink), #selector(reloadPane): return current != nil
    default: return true
    }
  }

  private func setupMenus() {
    let main = NSMenu()
    func menu(_ title: String) -> NSMenu {
      let menu = NSMenu(title: title)
      main.addItem(withTitle: title, action: nil, keyEquivalent: "").submenu = menu
      return menu
    }
    func item(
      _ menu: NSMenu, _ title: String, _ action: Selector, _ key: String, _ target: AnyObject? = nil
    ) {
      menu.addItem(withTitle: title, action: action, keyEquivalent: key).target = target
    }
    let app = menu("Lodge")
    item(app, "About Lodge", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), "", NSApp)
    app.addItem(.separator())
    item(app, "Hide Lodge", #selector(NSApplication.hide(_:)), "h", NSApp)
    item(app, "Quit Lodge", #selector(NSApplication.terminate(_:)), "q", NSApp)
    let file = menu("File")
    item(file, "New Window", #selector(newWindow), "n", self)
    item(file, "Open Lodge Link…", #selector(pasteLink), "o", self)
    item(file, "Copy Desktop Link", #selector(copyLink), "L", self)
    file.addItem(.separator())
    item(file, "Close Pane", #selector(closePane), "w", self)
    let edit = menu("Edit")
    for (name, key) in [
      ("Undo", "z"), ("Redo", "Z"), ("Cut", "x"), ("Copy", "c"), ("Paste", "v"),
      ("Select All", "a"),
    ] {
      item(
        edit, name,
        NSSelectorFromString(name == "Select All" ? "selectAll:" : name.lowercased() + ":"), key)
    }
    let view = menu("View")
    item(view, "Reload", #selector(reloadPane), "r", self)
    item(view, "Back", #selector(back), "[", self)
    item(view, "Forward", #selector(forward), "]", self)
    let window = menu("Window")
    item(window, "Split Workspace", #selector(splitWorkspace), "\\", self)
    item(window, "Move Focused Pane to New Window", #selector(detach), "", self)
    window.addItem(.separator())
    item(window, "Minimize", #selector(NSWindow.performMiniaturize(_:)), "m")
    NSApp.mainMenu = main
    NSApp.windowsMenu = window
  }
}
