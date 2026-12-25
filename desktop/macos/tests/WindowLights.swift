import AppKit

// Run with one native-resolution PNG crop per active traffic light on the light
// header. Leave a few pixels of plain header around each button.
func checkOutline(_ path: String) throws {
  let data = try Data(contentsOf: URL(fileURLWithPath: path))
  guard let image = NSBitmapImageRep(data: data),
    let background = image.colorAt(x: 0, y: 0)?.usingColorSpace(.sRGB)
  else { throw Failure("Unreadable image: " + path) }

  var bounds = CGRect.null
  for y in 0..<image.pixelsHigh {
    for x in 0..<image.pixelsWide {
      guard let color = image.colorAt(x: x, y: y)?.usingColorSpace(.sRGB) else {
        throw Failure("Unreadable pixel: " + path)
      }
      let contrast = max(abs(color.redComponent - background.redComponent),
        abs(color.greenComponent - background.greenComponent),
        abs(color.blueComponent - background.blueComponent))
      if contrast >= 0.25 { bounds = bounds.union(CGRect(x: x, y: y, width: 1, height: 1)) }
    }
  }
  guard !bounds.isNull, bounds.width == bounds.height else {
    throw Failure("\(path): visible bounds \(bounds)")
  }
  print("\(path): \(Int(bounds.width)) × \(Int(bounds.height)) pixels")
}

struct Failure: Error, CustomStringConvertible {
  let description: String
  init(_ description: String) { self.description = description }
}

do {
  let paths = CommandLine.arguments.dropFirst()
  guard !paths.isEmpty else { throw Failure("Pass a PNG crop for each window control.") }
  for path in paths { try checkOutline(path) }
} catch {
  FileHandle.standardError.write(Data("\(error)\n".utf8))
  exit(1)
}
