import Foundation

// Desktop links only open UI locations. Credentials, public capability links and
// one-shot commands (including agent prompts) must never enter restored state.
struct Routes {
  let home: URL
  init(home: URL = URL(string: "https://lodgeplatform.com/")!) { self.home = home }

  func owns(_ url: URL) -> Bool {
    url.scheme == home.scheme && url.host == home.host && url.port == home.port
      && url.user == nil && url.password == nil
  }

  func location(_ url: URL, allowPage: Bool = true) -> URL? {
    guard owns(url), var parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
    else { return nil }
    let path = parts.percentEncodedPath
    if path == "/" || path.isEmpty { return home }
    guard path.hasPrefix("/projects/") || path == "/projects" || path == "/status",
      path.range(of: #"^[A-Za-z0-9/_-]+$"#, options: .regularExpression) != nil
    else { return nil }
    let keys = [
      "conversation", "workspace_kind", "workspace_id", "agent", "library", "model", "tab",
      "folder", "branch",
    ]
    let query =
      parts.queryItems?.compactMap { item -> URLQueryItem? in
        guard let value = item.value else { return nil }
        if item.name == "page", allowPage,
          let nested = URL(string: value, relativeTo: home)?.absoluteURL,
          value.hasPrefix("/projects/"),
          nested.pathComponents.prefix(3) == url.pathComponents.prefix(3),
          let safe = location(nested, allowPage: false)
        {
          return URLQueryItem(name: "page", value: relativePath(safe))
        }
        guard keys.contains(item.name),
          value.range(of: #"^[A-Za-z0-9_-]+$"#, options: .regularExpression) != nil
        else { return nil }
        return item
      } ?? []
    parts.queryItems = query.isEmpty ? nil : query
    parts.fragment = nil
    return parts.url
  }

  func relativePath(_ url: URL) -> String {
    String(url.absoluteString.dropFirst(home.absoluteString.count - 1))
  }

  func openLink(_ input: URL) -> URL? {
    guard var parts = URLComponents(url: input, resolvingAgainstBaseURL: false) else { return nil }
    if parts.scheme == "lodge" { parts.scheme = home.scheme }
    guard let url = parts.url else { return nil }
    return location(url)
  }

  func desktopLink(_ url: URL) -> URL? {
    guard let safe = location(url),
      var parts = URLComponents(url: safe, resolvingAgainstBaseURL: false)
    else { return nil }
    parts.scheme = "lodge"
    return parts.url
  }
}

struct SavedWindow: Codable {
  var locations: [URL]
  var frame: CGRect
  var divider: Double
  var focus: Int
}
