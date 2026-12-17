// Panel connection (WebSocket, protocol v1 — protocol/PROTOCOL.md), command execution, status reporting.
//
// Threads: `q` owns the connection state (URLSession delegate queue, timers, network monitor). `work` runs the
// blocking display/DDC calls one at a time: commands and status polls.
import Foundation
import Network

final class Agent: NSObject, URLSessionWebSocketDelegate {
    let cfg: Config
    let plat: MacPlatform

    private let q = DispatchQueue(label: "deskswitch.agent")
    private let work = DispatchQueue(label: "deskswitch.work")
    private var session: URLSession!
    private var task: URLSessionWebSocketTask?
    private var gen = 0                 // connection generation; callbacks of older ones are ignored
    private var opened = false
    private var backoff = 1.0
    private var lastRx = Date()
    private var timers: [DispatchSourceTimer] = []
    private var retryItem: DispatchWorkItem?
    private var currentIP: String?
    private var lastStatusData: Data?
    private var statusPending = false
    private var pathMonitor: NWPathMonitor?
    private var lastPath: String?
    private var lastInputs: [String: Int] = [:]  // `work` only
    private var usbWatcher: UsbWatcher?
    private var usbSettle: DispatchWorkItem?

    // read by the menu (main thread)
    private let stateLock = NSLock()
    private var _connected = false
    private var _role: String?
    private var _lastError = ""

    var snapshot: (connected: Bool, role: String?, lastError: String) {
        stateLock.lock()
        defer { stateLock.unlock() }
        return (_connected, _role, _lastError)
    }

    private func setState(_ f: () -> Void) {
        stateLock.lock()
        f()
        stateLock.unlock()
    }

    init(cfg: Config, platform: MacPlatform) {
        self.cfg = cfg
        self.plat = platform
        super.init()
        let ops = OperationQueue()
        ops.maxConcurrentOperationCount = 1
        ops.underlyingQueue = q
        let conf = URLSessionConfiguration.ephemeral
        conf.waitsForConnectivity = false
        conf.connectionProxyDictionary = [:]
        session = URLSession(configuration: conf, delegate: self, delegateQueue: ops)
    }

    // MARK: public

    func start() {
        q.async { self.connect() }
        let m = NWPathMonitor()
        m.pathUpdateHandler = { [weak self] p in self?.pathChanged(p) }
        m.start(queue: q)
        pathMonitor = m
        usbWatcher = UsbWatcher(queue: q) { [weak self] in self?.usbChanged() }
        Log.info(usbWatcher != nil ? "watching USB hot-plug events"
                                   : "USB hot-plug events unavailable; relying on the \(Int(cfg.pollInterval))s poll")
    }

    /// A KVM switch moves several devices at once: report once the burst of hot-plug events is over.
    private func usbChanged() {  // on q
        usbSettle?.cancel()
        let item = DispatchWorkItem { [weak self] in
            guard let self = self, self.opened else { return }
            self.requestStatus(readInputs: false, force: false, urgent: true)
        }
        usbSettle = item
        q.asyncAfter(deadline: .now() + 0.4, execute: item)
    }

    /// Drop the connection (if any) and connect again right away.
    func reconnect() {
        q.async {
            Log.info("reconnect requested")
            self.backoff = 1
            self.connect()
        }
    }

    // MARK: connection

    private func teardown() {
        retryItem?.cancel()
        retryItem = nil
        timers.forEach { $0.cancel() }
        timers = []
        task?.cancel(with: .goingAway, reason: nil)
        task = nil
        opened = false
        setState { _connected = false }
    }

    private func connect() {
        teardown()
        gen += 1
        let g = gen
        guard let comps = URLComponents(string: cfg.server), let host = comps.host, !host.isEmpty else {
            Log.error("bad server address in config.json: \(cfg.server)")
            return
        }
        guard host.hasSuffix(".local") else {
            currentIP = nil
            openSocket(comps, g)
            return
        }
        DispatchQueue.global().async {
            let r = Result { try resolveIPv4(host) }
            self.q.async {
                guard g == self.gen else { return }
                switch r {
                case .success(let ip):
                    self.openTo(comps, ip, g)
                case .failure(let e):
                    // mDNS hiccup: try the last address the name resolved to
                    Log.info("panel connection: \(e)")
                    if let ip = self.cachedIP() {
                        Log.info("trying last known panel address \(ip)")
                        self.openTo(comps, ip, g)
                    } else {
                        self.fail(g, "\(e)")
                    }
                }
            }
        }
    }

    private func openTo(_ comps: URLComponents, _ ip: String, _ g: Int) {
        var c = comps
        c.host = ip
        currentIP = ip
        openSocket(c, g)
    }

    private func openSocket(_ comps: URLComponents, _ g: Int) {
        guard let url = comps.url else {
            fail(g, "bad url")
            return
        }
        var req = URLRequest(url: url)
        req.timeoutInterval = 10
        let t = session.webSocketTask(with: req)
        task = t
        t.resume()
        receive(t, g)
        q.asyncAfter(deadline: .now() + 6) { [weak self] in
            guard let self = self, g == self.gen, !self.opened else { return }
            self.fail(g, "timed out connecting to \(url.host ?? "?")")
        }
    }

    private func fail(_ g: Int, _ reason: String) {
        guard g == gen else { return }
        gen += 1
        teardown()
        Log.info("panel connection: \(reason)")
        setState { _lastError = reason }
        Log.info("reconnecting in \(Int(backoff))s")
        let item = DispatchWorkItem { [weak self] in self?.connect() }
        retryItem = item
        q.asyncAfter(deadline: .now() + backoff, execute: item)
        backoff = min(backoff * 2, 10)
    }

    private func pathChanged(_ p: NWPath) {
        let desc = "\(p.status) via " + (p.availableInterfaces.map { $0.name }.joined(separator: ","))
        guard desc != lastPath else { return }
        let first = lastPath == nil
        lastPath = desc
        Log.info("network: \(desc)")
        if first { return }
        if opened {
            send(["t": "ping"])  // a dead link shows up within the watchdog window
        } else if p.status == .satisfied {
            Log.info("network changed: reconnecting now")
            backoff = 1
            connect()
        }
    }

    private func cachedIP() -> String? {
        guard let s = try? String(contentsOf: Paths.file("panel_ip.txt"), encoding: .utf8) else { return nil }
        let ip = s.trimmingCharacters(in: .whitespacesAndNewlines)
        return ip.isEmpty ? nil : ip
    }

    private func rememberIP(_ ip: String) {
        if cachedIP() != ip { try? ip.write(to: Paths.file("panel_ip.txt"), atomically: true, encoding: .utf8) }
    }

    // MARK: URLSession delegate (on q)

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didOpenWithProtocol proto: String?) {
        guard webSocketTask === task, !opened else { return }
        opened = true
        backoff = 1
        lastRx = Date()
        lastStatusData = nil
        if let ip = currentIP { rememberIP(ip) }
        send(["t": "hello", "proto": 1, "agentId": cfg.agentId, "host": hostName(), "os": "macos",
              "version": agentVersion, "caps": plat.caps])
        requestStatus(readInputs: true, force: true)
        setState {
            _connected = true
            _lastError = ""
        }
        Log.info("connected to \(cfg.server) (\(currentIP ?? "-"))")
        startTimers(gen)
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
        guard webSocketTask === task else { return }
        fail(gen, "panel closed the connection (\(closeCode.rawValue))")
    }

    func urlSession(_ session: URLSession, task t: URLSessionTask, didCompleteWithError error: Error?) {
        guard t === task else { return }
        fail(gen, error.map { describe($0) } ?? "connection closed")
    }

    private func receive(_ t: URLSessionWebSocketTask, _ g: Int) {
        t.receive { [weak self] result in
            guard let self = self else { return }
            self.q.async {
                guard g == self.gen else { return }
                switch result {
                case .failure(let e):
                    self.fail(g, describe(e))
                case .success(let m):
                    self.lastRx = Date()
                    switch m {
                    case .string(let s): self.handle(s)
                    case .data(let d): self.handle(String(decoding: d, as: UTF8.self))
                    @unknown default: break
                    }
                    self.receive(t, g)
                }
            }
        }
    }

    private func startTimers(_ g: Int) {
        let quiet = max(15, cfg.pingInterval * 3)
        timers.append(timer(cfg.pingInterval) { [weak self] in
            guard let self = self, g == self.gen, self.opened else { return }
            let silent = Date().timeIntervalSince(self.lastRx)
            if silent > quiet {
                self.fail(g, String(format: "no reply from the panel for %.0fs", silent))
                return
            }
            self.send(["t": "ping"])
        })
        timers.append(timer(cfg.pollInterval) { [weak self] in  // safety net only
            self?.requestStatus(readInputs: false, force: false)
        })
    }

    private func timer(_ every: Double, _ fn: @escaping () -> Void) -> DispatchSourceTimer {
        let t = DispatchSource.makeTimerSource(queue: q)
        t.schedule(deadline: .now() + every, repeating: every)
        t.setEventHandler(handler: fn)
        t.resume()
        return t
    }

    // MARK: messages (on q)

    private func send(_ msg: [String: Any]) {
        guard let d = try? JSONSerialization.data(withJSONObject: msg, options: [.sortedKeys]) else { return }
        sendData(d)
    }

    private func sendData(_ d: Data) {
        guard let t = task, opened else { return }
        let g = gen
        t.send(.string(String(decoding: d, as: UTF8.self))) { [weak self] err in
            guard let self = self, let err = err else { return }
            self.q.async { self.fail(g, "send failed: \(describe(err))") }
        }
    }

    private func handle(_ text: String) {
        guard let d = text.data(using: .utf8),
              let msg = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] else {
            Log.warn("bad json from panel: \(text.prefix(200))")
            return
        }
        switch msg["t"] as? String {
        case "cmd":
            enqueue(msg)
        case "welcome", "role":
            let r = msg["role"] as? String
            setState { _role = r }
            Log.info("role: \(r ?? "?")")
        case "error":
            Log.error("panel error: \(text)")
        default:
            break  // pong, state and unknown types
        }
    }

    // MARK: status

    private func requestStatus(readInputs: Bool, force: Bool, urgent: Bool = false) {  // on q
        if statusPending && !force && !readInputs && !urgent { return }
        statusPending = true
        let g = gen
        work.async { self.collectAndSend(readInputs: readInputs, force: force, g: g, clearPending: true) }
    }

    private func collectAndSend(readInputs: Bool, force: Bool, g: Int, clearPending: Bool = false) {  // on work
        let st = collectStatus(readInputs)
        let d = try? JSONSerialization.data(withJSONObject: st, options: [.sortedKeys])
        q.async {
            if clearPending { self.statusPending = false }
            guard g == self.gen, self.opened, let d = d else { return }
            if force || d != self.lastStatusData {
                if let old = self.lastStatusData, let s = st["usb"] as? [String: Any],
                   let prev = (try? JSONSerialization.jsonObject(with: old)) as? [String: Any],
                   let p = prev["usb"] as? [String: Any], (p["kvmHere"] as? Bool) != (s["kvmHere"] as? Bool) {
                    Log.info("USB changed: kvmHere=\(s["kvmHere"] as? Bool ?? false)")
                }
                self.lastStatusData = d
                self.sendData(d)
            }
        }
    }

    private func collectStatus(_ readInputs: Bool) -> [String: Any] {  // on work
        var ds = plat.listDisplays(readInputs: readInputs)
        for i in ds.indices {
            if readInputs, let v = ds[i].input {
                lastInputs[ds[i].serial] = v
            } else {  // not read, or DDC busy right after a switch: the last known value
                ds[i].input = lastInputs[ds[i].serial]
            }
        }
        let vids = plat.usbVendorIDs()
        let present = cfg.kvmMarkers.filter { vids.contains($0.vid.uppercased()) }.map { $0.name }
        return ["t": "status", "displays": ds.map { $0.json },
                "usb": ["kvmHere": !present.isEmpty, "devices": present] as [String: Any]]
    }

    // MARK: commands

    private func enqueue(_ cmd: [String: Any]) {  // on q
        let g = gen
        work.async {
            // commands queued for a connection that is gone are dropped; the panel re-issues
            guard self.q.sync(execute: { g == self.gen }) else { return }
            let op = cmd["op"] as? String ?? ""
            let res = self.execute(cmd)
            self.q.async { if g == self.gen { self.send(res) } }
            self.collectAndSend(readInputs: op == "set_input" || op == "get_status", force: op == "get_status", g: g)
        }
    }

    private func execute(_ cmd: [String: Any]) -> [String: Any] {  // on work
        let id: Any = cmd["id"] ?? NSNull()
        let op = cmd["op"] as? String ?? ""
        let serial = cmd["serial"] as? String
        let t0 = Date()
        do {
            switch op {
            case "set_input":
                guard let s = serial, let v = (cmd["value"] as? NSNumber)?.intValue else {
                    throw PlatformError("bad_request", "serial/value missing")
                }
                try setInput(s, v)
            case "display_disable":
                guard let s = serial else { throw PlatformError("bad_request", "serial missing") }
                try plat.disableDisplay(s)
            case "display_enable":
                guard let s = serial else { throw PlatformError("bad_request", "serial missing") }
                try plat.enableDisplay(s)
            case "get_status":
                break
            default:
                throw PlatformError("unknown_op", op)
            }
        } catch let e as PlatformError {
            Log.warn("cmd \(id) \(op) failed: \(e)")
            var r: [String: Any] = ["t": "result", "id": id, "ok": false, "error": e.code]
            if !e.detail.isEmpty { r["detail"] = e.detail }
            return r
        } catch {
            Log.error("cmd \(id) \(op) crashed: \(error)")
            return ["t": "result", "id": id, "ok": false, "error": "internal", "detail": "\(error)"]
        }
        Log.info("cmd \(id) \(op) ok (" + String(format: "%.1f", Date().timeIntervalSince(t0)) + "s)")
        return ["t": "result", "id": id, "ok": true]
    }

    private func setInput(_ serial: String, _ value: Int) throws {  // on work
        // right after display_enable the monitor is re-enumerated for a moment: retry briefly
        let retryUntil = Date().addingTimeInterval(5)
        while true {
            do {
                try plat.setInput(serial, value)
                break
            } catch let e as PlatformError
                        where ["display_not_found", "display_inactive", "ddc_failed"].contains(e.code)
                        && Date() < retryUntil {
                Thread.sleep(forTimeInterval: 0.5)
            }
        }
        // verify; the ASUS takes several seconds to switch and reads may fail meanwhile
        let end = Date().addingTimeInterval(12)
        var seen: [Int?] = []
        while Date() < end {
            Thread.sleep(forTimeInterval: 0.5)
            let cur = plat.getInput(serial)
            if seen.isEmpty || seen[seen.count - 1] != cur { seen.append(cur) }
            if cur == value {
                lastInputs[serial] = value
                return
            }
        }
        let readbacks = seen.map { $0.map { String($0) } ?? "nil" }.joined(separator: ",")
        Log.info("set_input \(serial)=\(value) readbacks: \(readbacks)")
        if seen.contains(where: { $0 != nil }) {
            throw PlatformError("ddc_timeout", "input did not become \(value) (read \(readbacks))")
        }
        lastInputs[serial] = value  // not readable back: trust the successful write
    }
}
