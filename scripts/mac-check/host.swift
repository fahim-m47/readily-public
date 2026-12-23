// A window around one WKWebView, the web engine Readily's own window uses.
// `readily-check-host URL` opens it, and while the page's title says "ready"
// it hands the web view a mouse click at the middle of the window (mouseDown and
// mouseUp called on the view itself, which skips the first-mouse check of a
// window that is not key), because that click is what lets the page's audio
// context start. A page that sets its title to "started" is left alone. The
// program ends on SIGTERM, when its window closes, or when its standard input
// closes, which is what happens when the script that started it dies. It
// keeps nothing on disk: the web view uses a non-persistent data store.
import Cocoa
import WebKit

final class Host: NSObject, NSWindowDelegate {
  let window: NSWindow
  let web: WKWebView

  init(url: URL) {
    let config = WKWebViewConfiguration()
    config.mediaTypesRequiringUserActionForPlayback = []
    config.websiteDataStore = WKWebsiteDataStore.nonPersistent()
    let frame = NSRect(x: 0, y: 0, width: 560, height: 280)
    web = WKWebView(frame: frame, configuration: config)
    window = NSWindow(
      contentRect: frame, styleMask: [.titled, .closable], backing: .buffered, defer: false)
    super.init()
    window.title = "Readily check"
    window.contentView = web
    window.delegate = self
    window.level = .floating
    window.center()
    web.load(URLRequest(url: url))
  }

  func windowWillClose(_ notification: Notification) {
    NSApp.terminate(nil)
  }

  func clickIfReady() {
    guard web.title == "ready" else { return }
    let inWindow = web.convert(NSPoint(x: web.bounds.midX, y: web.bounds.midY), to: nil)
    for type in [NSEvent.EventType.leftMouseDown, NSEvent.EventType.leftMouseUp] {
      if let event = NSEvent.mouseEvent(
        with: type, location: inWindow, modifierFlags: [],
        timestamp: ProcessInfo.processInfo.systemUptime,
        windowNumber: window.windowNumber, context: nil, eventNumber: 0,
        clickCount: 1, pressure: 1)
      {
        if type == .leftMouseDown { web.mouseDown(with: event) } else { web.mouseUp(with: event) }
      }
    }
  }
}

guard CommandLine.arguments.count == 2, let url = URL(string: CommandLine.arguments[1]) else {
  FileHandle.standardError.write(Data("usage: readily-check-host URL\n".utf8))
  exit(2)
}
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let host = Host(url: url)
host.window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { _ in host.clickIfReady() }
signal(SIGTERM) { _ in exit(0) }
DispatchQueue.global().async {
  while !FileHandle.standardInput.availableData.isEmpty {}
  exit(0)
}
app.run()
