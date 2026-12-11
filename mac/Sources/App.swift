// Menu-bar UI and start-at-login (LaunchAgent).
import AppKit

enum Autostart {
    static let label = "com.deskswitch.agent"

    static var plistURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(label).plist")
    }

    static var isEnabled: Bool { FileManager.default.fileExists(atPath: plistURL.path) }

    /// The executable to start at login. A Homebrew install uses the stable opt/ path, not the versioned Cellar one.
    static var executable: String {
        let p = Bundle.main.executablePath ?? CommandLine.arguments[0]
        for marker in ["/Cellar/deskswitch/", "/opt/deskswitch/"] {
            if let r = p.range(of: marker) {
                return String(p[..<r.lowerBound]) + "/opt/deskswitch/DeskSwitch.app/Contents/MacOS/DeskSwitch"
            }
        }
        return p
    }

    static func set(_ on: Bool) {
        let url = plistURL
        guard on else {
            try? FileManager.default.removeItem(at: url)
            return
        }
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        let plist: [String: Any] = [
            "Label": label,
            "ProgramArguments": [executable],
            "RunAtLoad": true,
            "KeepAlive": ["SuccessfulExit": false],  // restart after a crash, not after "Çıkış"
            "ProcessType": "Interactive",
            "LimitLoadToSessionType": "Aqua",
        ]
        if let d = try? PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0) {
            try? d.write(to: url, options: .atomic)
        }
    }

    static var underLaunchd: Bool { ProcessInfo.processInfo.environment["XPC_SERVICE_NAME"] == label }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    let agent: Agent
    private var item: NSStatusItem!
    private let statusLine = NSMenuItem(title: "Panel: bağlantı yok", action: nil, keyEquivalent: "")
    private var autoItem: NSMenuItem!
    private var shown: String?

    init(agent: Agent) {
        self.agent = agent
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let menu = NSMenu()
        menu.autoenablesItems = false
        statusLine.isEnabled = false
        menu.addItem(statusLine)
        let ver = NSMenuItem(title: "DeskSwitch \(agentVersion)", action: nil, keyEquivalent: "")
        ver.isEnabled = false
        menu.addItem(ver)
        menu.addItem(entry("Bağlantıyı yenile", #selector(reconnect)))
        menu.addItem(entry("Yeniden başlat", #selector(restart)))
        menu.addItem(.separator())
        autoItem = entry("Oturum açılınca başlat", #selector(toggleAutostart))
        menu.addItem(autoItem)
        menu.addItem(entry("Ayarlar / log klasörü", #selector(openFolder)))
        menu.addItem(.separator())
        menu.addItem(entry("Çıkış", #selector(quit)))
        item.menu = menu
        refresh()
        Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.refresh() }
        agent.start()
    }

    private func entry(_ title: String, _ sel: Selector) -> NSMenuItem {
        let i = NSMenuItem(title: title, action: sel, keyEquivalent: "")
        i.target = self
        return i
    }

    private func refresh() {
        autoItem.state = Autostart.isEnabled ? .on : .off
        let s = agent.snapshot
        let text: String
        if s.connected {
            text = "Panel: bağlı (\(s.role ?? "?"))"
        } else if !s.lastError.isEmpty {
            let e = s.lastError.count > 60 ? String(s.lastError.prefix(57)) + "…" : s.lastError
            text = "Panel: bağlantı yok — \(e)"
        } else {
            text = "Panel: bağlantı yok"
        }
        guard text != shown, let button = item.button else { return }
        shown = text
        statusLine.title = text
        let symbol = s.connected ? "display" : "display.trianglebadge.exclamationmark"
        if let img = NSImage(systemSymbolName: symbol, accessibilityDescription: "DeskSwitch")
            ?? NSImage(systemSymbolName: "display", accessibilityDescription: "DeskSwitch") {
            img.isTemplate = true
            button.image = img
            button.title = ""
        } else {
            button.title = s.connected ? "DS" : "DS!"
        }
        button.appearsDisabled = !s.connected
        button.toolTip = "DeskSwitch: " + (s.connected ? "bağlı" : "bağlantı yok")
    }

    @objc private func reconnect() { agent.reconnect() }

    @objc private func restart() {
        Log.info("restart requested from the menu")
        if Autostart.underLaunchd {
            Log.flush()
            exit(1)  // launchd starts us again (KeepAlive: SuccessfulExit=false)
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        p.arguments = ["-n", Bundle.main.bundlePath, "--args", "--restart"]  // the new copy waits for our lock
        try? p.run()
        Log.flush()
        exit(0)
    }

    @objc private func toggleAutostart() {
        Autostart.set(!Autostart.isEnabled)
        refresh()
    }

    @objc private func openFolder() { NSWorkspace.shared.open(Paths.dir) }

    @objc private func quit() {
        Log.info("exiting")
        Log.flush()
        exit(0)
    }
}
