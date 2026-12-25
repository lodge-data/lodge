import AppKit

@MainActor
final class LodgeWindow: NSWindow {
  private var press: NSEvent?

  override func sendEvent(_ event: NSEvent) {
    if event.type == .leftMouseDown { press = event }
    if event.type == .leftMouseUp { press = nil }
    super.sendEvent(event)
  }

  func dragFromHeader() {
    guard let event = press, NSEvent.pressedMouseButtons & 1 != 0, !styleMask.contains(.fullScreen)
    else { return }
    press = nil
    if event.clickCount == 2 { performZoom(nil) } else { performDrag(with: event) }
  }
}

@MainActor
final class WorkspaceWindow: NSWindowController, NSWindowDelegate {
  private let split = NSSplitView()
  var onClose: (() -> Void)?
  var onSplit: (() -> Void)?
  var onDetach: (() -> Void)?
  var panes: [WorkspacePane] { split.arrangedSubviews.compactMap { $0 as? WorkspacePane } }
  var active: WorkspacePane? {
    let responder = window?.firstResponder as? NSView
    return panes.first { responder?.isDescendant(of: $0) == true } ?? lastFocused ?? panes.first
  }
  private weak var lastFocused: WorkspacePane?

  init(panes: [WorkspacePane], saved: SavedWindow? = nil) {
    let w = LodgeWindow(
      contentRect: NSRect(x: 0, y: 0, width: 1180, height: 800),
      styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
      backing: .buffered, defer: false
    )
    super.init(window: w)
    w.title = "Lodge"
    w.titleVisibility = .hidden
    w.titlebarAppearsTransparent = true
    w.titlebarSeparatorStyle = .none
    w.isReleasedWhenClosed = false
    w.tabbingMode = .disallowed
    w.minSize = NSSize(width: 540, height: 380)
    w.delegate = self
    split.isVertical = true
    split.dividerStyle = .thin
    w.contentView = split
    if #available(macOS 26, *) {
      // The glass rim loses contrast against the light workspace header.
      for type: NSWindow.ButtonType in [.closeButton, .miniaturizeButton, .zoomButton] {
        guard let button = w.standardWindowButton(type) else { continue }
        let bounds = button.bounds
        let diameter = min(bounds.width, bounds.height)
        let rim = CALayer()
        rim.bounds.size = CGSize(width: diameter, height: diameter)
        rim.position = CGPoint(x: bounds.midX, y: bounds.midY)
        rim.zPosition = 1
        rim.cornerRadius = diameter / 2
        rim.borderWidth = 0.5
        rim.borderColor = NSColor.black.withAlphaComponent(0.32).cgColor
        button.wantsLayer = true
        button.layer?.addSublayer(rim)
      }
    }
    let frame = saved?.frame ?? w.frame
    if saved != nil, NSScreen.screens.contains(where: { $0.visibleFrame.intersects(frame) }) {
      w.setFrame(
        w.constrainFrameRect(
          frame, to: NSScreen.screens.first { $0.visibleFrame.intersects(frame) }), display: false)
    } else {
      if let screen = NSScreen.main {
        w.setFrame(w.constrainFrameRect(frame, to: screen), display: false)
      }
      w.center()
    }
    for pane in panes { add(pane) }
    if panes.count == 2 { setDivider(saved?.divider ?? 0.5) }
    focus(panes.indices.contains(saved?.focus ?? 0) ? panes[saved?.focus ?? 0] : panes[0])
  }
  required init?(coder: NSCoder) { fatalError("Use init(panes:saved:)") }

  func focus(_ pane: WorkspacePane) {
    lastFocused = pane
    window?.makeFirstResponder(pane.web)
  }
  func add(_ pane: WorkspacePane) {
    split.addArrangedSubview(pane)
    split.adjustSubviews()
    if panes.count == 2 { setDivider(0.5) }
    layoutWindowControls()
    focus(pane)
  }
  func remove(_ pane: WorkspacePane) {
    pane.removeFromSuperview()
    split.adjustSubviews()
    if let first = panes.first { focus(first) }
    layoutWindowControls()
  }
  private func layoutWindowControls() {
    for (index, pane) in panes.enumerated() {
      pane.showsWindowControls = index == 0 && window?.styleMask.contains(.fullScreen) == false
    }
  }
  func windowDidEnterFullScreen(_ notification: Notification) { layoutWindowControls() }
  func windowDidExitFullScreen(_ notification: Notification) { layoutWindowControls() }
  func setDivider(_ fraction: Double) {
    split.setPosition(split.bounds.width * min(max(fraction, 0.12), 0.88), ofDividerAt: 0)
  }
  func windowWillClose(_ notification: Notification) { onClose?() }
  var saved: SavedWindow {
    SavedWindow(
      locations: panes.map(\.resumeURL), frame: window!.frame,
      divider: (panes.first?.frame.width ?? 0) / max(split.bounds.width, 1),
      focus: panes.firstIndex { $0 === active } ?? 0)
  }
}
