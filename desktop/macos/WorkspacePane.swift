import AppKit
import WebKit

@MainActor
final class WorkspacePane: NSView, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate,
  WKScriptMessageHandler
{
  // The transparent native title bar places its buttons above the leading pane.
  // This small drag surface occupies the same corner as the standard buttons.
  private final class WindowHandle: NSView {
    override func mouseDown(with event: NSEvent) {
      if event.clickCount == 2 {
        window?.performZoom(nil)
      } else {
        window?.performDrag(with: event)
      }
    }
  }
  private let windowHandle = WindowHandle()
  var showsWindowControls = false {
    didSet {
      guard showsWindowControls != oldValue else { return }
      windowHandle.isHidden = !showsWindowControls
      updateWindowInset()
    }
  }
  let web: WKWebView
  let routes: Routes
  private(set) var resumeURL: URL
  var openWindow: ((URL) -> Void)?
  private var downloads: [WKDownload: (temporary: URL, destination: URL)] = [:]
  private var requested: URL
  private var titleObserver: NSKeyValueObservation?
  private var urlObserver: NSKeyValueObservation?
  private let retry = NSButton(title: "Reconnect to Lodge", target: nil, action: nil)
  private let locationScript = """
    const report = () => window.webkit.messageHandlers.locationChanged.postMessage({
      page: location.href, selected: document.querySelector('meta[name="lodge-workspace-location"]')?.content || ""
    });
    new MutationObserver(report).observe(document.head, {subtree:true, childList:true, attributes:true,
      attributeFilter:["content"]});
    report();
    document.addEventListener('mousedown', event => {
      const el = event.target;
      if (!event.isTrusted || event.button !== 0 || !(el instanceof Element)) return;
      const header = el.closest('header:has(~ main#main-content), aside.bg-sidebar > :first-child');
      if (!header && (event.clientY > 26 || el.closest('main, aside, [role=dialog], [role=menu]'))) return;
      if (el.closest('button, a, input, select, textarea, summary, [contenteditable=true], [role=button], [role=tab], [role=separator], [draggable=true]')) return;
      window.webkit.messageHandlers.dragHeader.postMessage(null);
    }, true);
    """

  init(routes: Routes, url: URL) {
    self.routes = routes
    requested = url
    resumeURL = routes.location(url) ?? routes.home
    let config = WKWebViewConfiguration()
    config.preferences.isElementFullscreenEnabled = true
    let world = WKContentWorld.world(name: "Lodge workspace location")
    config.userContentController.addUserScript(
      WKUserScript(
        source: locationScript,
        injectionTime: .atDocumentEnd, forMainFrameOnly: true, in: world))
    web = WKWebView(frame: .zero, configuration: config)
    super.init(frame: NSRect(x: 0, y: 0, width: 900, height: 680))
    config.userContentController.add(self, contentWorld: world, name: "locationChanged")
    config.userContentController.add(self, contentWorld: world, name: "dragHeader")
    web.navigationDelegate = self
    web.uiDelegate = self
    web.allowsBackForwardNavigationGestures = true
    web.frame = bounds
    web.autoresizingMask = [.width, .height]
    addSubview(web)
    windowHandle.frame = NSRect(x: 0, y: bounds.height - 26, width: 78, height: 26)
    windowHandle.autoresizingMask = [.maxXMargin, .minYMargin]
    windowHandle.isHidden = true
    addSubview(windowHandle)
    retry.setAccessibilityLabel("Reconnect to Lodge")
    retry.target = self
    retry.action = #selector(reconnect)
    retry.isHidden = true
    retry.translatesAutoresizingMaskIntoConstraints = false
    addSubview(retry)
    NSLayoutConstraint.activate([
      retry.centerXAnchor.constraint(equalTo: centerXAnchor),
      retry.centerYAnchor.constraint(equalTo: centerYAnchor),
    ])
    titleObserver = web.observe(\.title) { [weak self] _, _ in
      MainActor.assumeIsolated { self?.window?.title = self?.web.title ?? "Lodge" }
    }
    urlObserver = web.observe(\.url) { [weak self] _, _ in
      MainActor.assumeIsolated { self?.readLocation() }
    }
    load(url)
  }

  required init?(coder: NSCoder) { fatalError("Use init(routes:url:)") }

  func dispose() {
    web.configuration.userContentController.removeScriptMessageHandler(
      forName: "locationChanged",
      contentWorld: .world(name: "Lodge workspace location"))
    web.configuration.userContentController.removeScriptMessageHandler(
      forName: "dragHeader", contentWorld: .world(name: "Lodge workspace location"))
    for (download, files) in downloads {
      download.cancel { _ in }
      cleanupDownload(files.temporary)
    }
    downloads.removeAll()
    web.stopLoading()
  }

  func load(_ url: URL) {
    requested = url
    resumeURL = routes.location(url) ?? routes.home
    retry.isHidden = true
    web.isHidden = false
    web.load(URLRequest(url: url))
  }

  @objc func reconnect() { load(requested) }

  private func updateWindowInset() {
    // Document start and React route changes have different lifetimes. Keep the
    // rules scoped to this document and toggle them when a live pane moves.
    web.callAsyncJavaScript(
      """
      document.documentElement.toggleAttribute('data-lodge-window-controls', leading);
      if (!document.head || document.getElementById('lodge-window-inset')) return;
      const style = document.createElement('style');
      style.id = 'lodge-window-inset';
      style.textContent = `
        header:has(~ main#main-content), aside.bg-sidebar > :first-child {
          height: 32px; flex-shrink: 0;
        }
        html[data-lodge-window-controls] aside.bg-sidebar > :first-child {
          background: var(--background);
        }
        html[data-lodge-window-controls] aside.bg-sidebar > :first-child.justify-between > div:first-child {
          display: none;
        }
        html[data-lodge-window-controls] aside.bg-sidebar > :first-child > :has(> button) {
          position: fixed; left: 78px; top: 2px; z-index: 2;
        }
        html[data-lodge-window-controls] aside.bg-sidebar > :first-child button {
          width: 28px; height: 28px;
        }
        html[data-lodge-window-controls] div:has(> aside.bg-sidebar) + [role=separator] {
          background: linear-gradient(to bottom, var(--background) 31px, var(--border) 31px);
        }
        html[data-lodge-window-controls] header:has(~ main#main-content) {
          --window-header-inset: 78px;
          padding-inline-start: max(8px, calc(var(--window-header-inset) + 100% - 100vw));
        }
        html[data-lodge-window-controls]:has(aside.bg-sidebar) header:has(~ main#main-content) {
          --window-header-inset: 114px;
        }
      `;
      document.head.append(style);
      """, arguments: ["leading": showsWindowControls], in: nil, in: .defaultClient,
      completionHandler: nil)
  }
  func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
    updateWindowInset()
  }
  func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
    updateWindowInset()
  }

  private func readLocation() {
    guard let url = web.url, routes.owns(url) else { return }
    resumeURL = routes.location(url) ?? routes.home
    // SPA history changes can happen without a change to the selected tab.
    web.evaluateJavaScript(
      "document.querySelector('meta[name=\"lodge-workspace-location\"]')?.content",
      in: nil, in: .defaultClient
    ) { [weak self] result in
      if case .success(let value) = result, let selected = value as? String {
        self?.record(page: url, selected: selected)
      }
    }
  }

  private func record(page: URL, selected: String) {
    guard page == web.url, let safe = routes.location(page) else { return }
    resumeURL = safe
    guard page.lastPathComponent == "research", !selected.isEmpty,
      let selection = URL(string: selected, relativeTo: routes.home)?.absoluteURL,
      let target = routes.location(selection),
      target.pathComponents.prefix(3) == page.pathComponents.prefix(3),
      var components = URLComponents(url: safe, resolvingAgainstBaseURL: false)
    else { return }
    var query =
      components.queryItems?.filter {
        !["workspace_kind", "workspace_id", "library", "page"].contains($0.name)
      } ?? []
    if target.path == page.path {
      query +=
        URLComponents(url: target, resolvingAgainstBaseURL: false)?.queryItems?.filter {
          ["workspace_kind", "workspace_id"].contains($0.name)
        } ?? []
    } else {
      query.append(URLQueryItem(name: "page", value: routes.relativePath(target)))
    }
    components.queryItems = query
    if let url = components.url { resumeURL = routes.location(url) ?? safe }
  }

  func userContentController(
    _ controller: WKUserContentController, didReceive message: WKScriptMessage
  ) {
    if message.name == "dragHeader" {
      guard message.frameInfo.isMainFrame, let url = web.url, routes.owns(url) else { return }
      (window as? LodgeWindow)?.dragFromHeader()
      return
    }
    guard message.frameInfo.isMainFrame, let payload = message.body as? [String: String],
      let page = payload["page"].flatMap(URL.init(string:)), let selected = payload["selected"]
    else { return }
    record(page: page, selected: selected)
  }

  func webView(
    _ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
    decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
  ) {
    guard let url = action.request.url else {
      decisionHandler(.cancel)
      return
    }
    if action.shouldPerformDownload && (routes.owns(url) || url.scheme == "blob") {
      decisionHandler(.download)
      return
    }
    if action.targetFrame?.isMainFrame == false {
      decisionHandler(
        ["https", "about", "blob", "data", routes.home.scheme].contains(url.scheme)
          ? .allow : .cancel)
      return
    }
    if routes.owns(url) {
      if action.targetFrame == nil
        || (action.navigationType == .linkActivated && action.modifierFlags.contains(.command))
      {
        openWindow?(url)
        decisionHandler(.cancel)
      } else {
        decisionHandler(.allow)
      }
    } else {
      if action.navigationType == .linkActivated, action.sourceFrame.isMainFrame,
        ["https", "http", "mailto"].contains(url.scheme)
      {
        NSWorkspace.shared.open(url)
      }
      decisionHandler(.cancel)
    }
  }

  func webView(
    _ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
    decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
  ) {
    let disposition = (response.response as? HTTPURLResponse)?.value(
      forHTTPHeaderField: "Content-Disposition")
    if response.isForMainFrame, let url = response.response.url, !routes.owns(url) {
      decisionHandler(.cancel)
    } else if !response.canShowMIMEType || disposition?.lowercased().hasPrefix("attachment") == true
    {
      decisionHandler(.download)
    } else {
      decisionHandler(.allow)
    }
  }

  func webView(
    _ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload
  ) {
    download.delegate = self
  }
  func webView(
    _ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload
  ) {
    download.delegate = self
  }
  func download(
    _ download: WKDownload, decideDestinationUsing response: URLResponse,
    suggestedFilename: String, completionHandler: @escaping (URL?) -> Void
  ) {
    guard let window else {
      completionHandler(nil)
      return
    }
    let panel = NSSavePanel()
    panel.nameFieldStringValue = (suggestedFilename as NSString).lastPathComponent
    panel.beginSheetModal(for: window) { [weak self] result in
      guard let self, result == .OK, let destination = panel.url else {
        completionHandler(nil)
        return
      }
      let temporary = FileManager.default.temporaryDirectory.appendingPathComponent(
        UUID().uuidString)
      self.downloads[download] = (temporary, destination)
      completionHandler(temporary)
    }
  }
  func downloadDidFinish(_ download: WKDownload) {
    guard let files = downloads.removeValue(forKey: download) else { return }
    do {
      let manager = FileManager.default
      if manager.fileExists(atPath: files.destination.path) {
        _ = try manager.replaceItemAt(files.destination, withItemAt: files.temporary)
      } else {
        try manager.moveItem(at: files.temporary, to: files.destination)
      }
    } catch {
      cleanupDownload(files.temporary)
      NSApp.presentError(error)
    }
  }
  private func cleanupDownload(_ url: URL) {
    guard FileManager.default.fileExists(atPath: url.path) else { return }
    do { try FileManager.default.removeItem(at: url) } catch {
      NSLog("Could not remove partial Lodge download: %@", error.localizedDescription)
    }
  }
  func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
    if let files = downloads.removeValue(forKey: download) { cleanupDownload(files.temporary) }
    if (error as NSError).code != NSURLErrorCancelled { NSApp.presentError(error) }
  }
  func webView(
    _ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
    initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void
  ) {
    guard let window else {
      completionHandler(nil)
      return
    }
    let panel = NSOpenPanel()
    panel.allowsMultipleSelection = parameters.allowsMultipleSelection
    panel.canChooseDirectories = parameters.allowsDirectories
    panel.beginSheetModal(for: window) { result in
      completionHandler(result == .OK ? panel.urls : nil)
    }
  }

  func webView(
    _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
    withError error: Error
  ) {
    let failure = error as NSError
    if failure.domain == NSURLErrorDomain && failure.code == NSURLErrorCancelled { return }
    if failure.domain == "WebKitErrorDomain" && failure.code == 102 { return }
    requested =
      ((error as NSError).userInfo[NSURLErrorFailingURLErrorKey] as? URL).flatMap {
        routes.owns($0) ? $0 : nil
      } ?? resumeURL
    showRetry()
  }
  func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
    self.webView(webView, didFailProvisionalNavigation: navigation, withError: error)
  }
  func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
    requested = resumeURL
    showRetry()
  }
  private func showRetry() {
    web.isHidden = true
    retry.isHidden = false
    window?.makeFirstResponder(retry)
  }
}
