import AppKit

MainActor.assumeIsolated {
  let app = NSApplication.shared
  let desktop = DesktopApp()
  app.setActivationPolicy(.regular)
  app.delegate = desktop
  withExtendedLifetime(desktop) { app.run() }
}
