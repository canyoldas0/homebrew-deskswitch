// Paths, logging, config and small helpers shared by the app and the CLI.
import Foundation

let agentVersion = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "dev"

enum Paths {
    /// ~/Library/Application Support/DeskSwitch (same folder the Python agent used: config, agent id, logs).
    static let dir: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let d = base.appendingPathComponent("DeskSwitch", isDirectory: true)
        try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        return d
    }()

    static func file(_ name: String) -> URL { dir.appendingPathComponent(name) }
}

func readJSON(_ name: String) -> Any? {
    guard let d = try? Data(contentsOf: Paths.file(name)) else { return nil }
    return try? JSONSerialization.jsonObject(with: d)
}

func writeJSON(_ obj: Any, _ name: String) {
    if let d = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]) {
        try? d.write(to: Paths.file(name), options: .atomic)
    }
}

// MARK: - log

enum Log {
    private static let queue = DispatchQueue(label: "deskswitch.log")
    private static var handle: FileHandle?
    /// CLI: also print to stderr.
    static var echo = false

    private static let fmt: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd HH:mm:ss,SSS"
        return f
    }()

    static func open() {
        let url = Paths.file("agent.log")
        let fm = FileManager.default
        if let size = (try? fm.attributesOfItem(atPath: url.path))?[.size] as? NSNumber, size.intValue > 1_000_000 {
            let old = Paths.file("agent.log.1")
            try? fm.removeItem(at: old)
            try? fm.moveItem(at: url, to: old)
        }
        if !fm.fileExists(atPath: url.path) { fm.createFile(atPath: url.path, contents: nil) }
        handle = try? FileHandle(forWritingTo: url)
        handle?.seekToEndOfFile()
    }

    static func info(_ msg: String) { write("INFO", msg) }
    static func warn(_ msg: String) { write("WARNING", msg) }
    static func error(_ msg: String) { write("ERROR", msg) }

    private static func write(_ level: String, _ msg: String) {
        let line = "\(fmt.string(from: Date())) \(level) deskswitch: \(msg)\n"
        queue.async {
            guard let d = line.data(using: .utf8) else { return }
            handle?.write(d)
            if echo { FileHandle.standardError.write(d) }
        }
    }

    /// Wait until everything logged so far is written (before exit()).
    static func flush() { queue.sync {} }
}

// MARK: - config

struct KvmMarker {
    let vid: String
    let name: String
}

/// config.json, shared with the Python agent (same keys), so the agent id stays the same.
final class Config {
    var agentId = UUID().uuidString.lowercased()
    var server = "ws://deskswitch.local/ws"
    var kvmMarkers = [KvmMarker(vid: "31E3", name: "Wooting"), KvmMarker(vid: "1235", name: "Focusrite")]
    var pollInterval = 10.0  // safety-net status poll; USB changes are pushed as they happen
    var pingInterval = 5.0

    static func load() -> Config {
        let c = Config()
        guard var data = try? Data(contentsOf: Paths.file("config.json")) else {
            c.save()  // persist the generated agent id
            return c
        }
        if data.starts(with: [0xEF, 0xBB, 0xBF]) { data = data.dropFirst(3) }  // BOM
        guard let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            Log.error("config.json unreadable, using defaults")
            return c
        }
        if let v = o["agent_id"] as? String, !v.isEmpty { c.agentId = v }
        if let v = o["server"] as? String, !v.isEmpty { c.server = v }
        if let v = o["kvm_markers"] as? [[String: Any]] {
            c.kvmMarkers = v.compactMap { m in
                guard let vid = m["vid"] as? String else { return nil }
                return KvmMarker(vid: vid.uppercased(), name: (m["name"] as? String) ?? vid)
            }
        }
        if let v = o["poll_interval"] as? Double { c.pollInterval = max(1, v) }
        if let v = o["ping_interval"] as? Double { c.pingInterval = max(1, v) }
        return c
    }

    func save() {
        writeJSON([
            "agent_id": agentId, "server": server, "hotkeys": [String: String](),
            "kvm_markers": kvmMarkers.map { ["vid": $0.vid, "name": $0.name] },
            "poll_interval": pollInterval, "ping_interval": pingInterval,
        ], "config.json")
    }
}

// MARK: - misc

func hostName() -> String {
    var b = [CChar](repeating: 0, count: 256)
    gethostname(&b, 255)
    return String(cString: b)
}

struct ResolveError: Error, CustomStringConvertible {
    let description: String
}

/// IPv4-only lookup. The panel answers mDNS A queries but not AAAA; a plain A+AAAA lookup of its .local name
/// fails on macOS.
func resolveIPv4(_ host: String) throws -> String {
    var hints = addrinfo()
    hints.ai_family = AF_INET
    hints.ai_socktype = SOCK_STREAM
    var res: UnsafeMutablePointer<addrinfo>?
    let rc = getaddrinfo(host, nil, &hints, &res)
    guard rc == 0, let first = res else {
        throw ResolveError(description: "[Errno \(rc)] \(String(cString: gai_strerror(rc))) (\(host))")
    }
    defer { freeaddrinfo(res) }
    guard let sa = first.pointee.ai_addr else { throw ResolveError(description: "no address for \(host)") }
    var addr = sa.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { $0.pointee.sin_addr }
    var buf = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
    inet_ntop(AF_INET, &addr, &buf, socklen_t(INET_ADDRSTRLEN))
    return String(cString: buf)
}

func describe(_ e: Error) -> String {
    let ns = e as NSError
    var s = ns.localizedDescription
    if let u = ns.userInfo[NSUnderlyingErrorKey] as? NSError {
        s += " [\(u.domain) \(u.code)]"
    } else {
        s += " [\(ns.domain) \(ns.code)]"
    }
    if let code = ns.userInfo["_kCFStreamErrorCodeKey"] as? Int, (ns.userInfo["_kCFStreamErrorDomainKey"] as? Int) == 1 {
        s += " errno \(code)"
    }
    return s
}

/// One instance per user: flock on agent.lock (the Python agent used the same file, so they exclude each other).
func acquireInstanceLock(wait: Double) -> Int32? {
    let fd = Darwin.open(Paths.file("agent.lock").path, O_CREAT | O_WRONLY, 0o644)
    if fd < 0 { return nil }
    let end = Date().addingTimeInterval(wait)
    while true {
        if flock(fd, LOCK_EX | LOCK_NB) == 0 { return fd }
        if Date() > end {
            close(fd)
            return nil
        }
        usleep(500_000)
    }
}
