// Displays (CoreGraphics + IORegistry), DDC/CI (IOAVService, Apple Silicon), enable/disable (private
// CGSConfigureDisplayEnabled, "for session"), USB vendor ids.
import CoreGraphics
import Foundation
import IOKit

struct PlatformError: Error, CustomStringConvertible {
    let code: String
    let detail: String
    init(_ code: String, _ detail: String = "") {
        self.code = code
        self.detail = detail
    }
    var description: String { detail.isEmpty ? code : "\(code): \(detail)" }
}

struct DisplayInfo {
    let serial: String
    let name: String
    let attached: Bool
    let enabled: Bool
    var input: Int?

    var json: [String: Any] {
        let inp: Any = input.map { NSNumber(value: $0) as Any } ?? NSNull()
        return ["serial": serial, "name": name, "attached": attached, "enabled": enabled, "input": inp]
    }
}

// MARK: - IORegistry

func ioProp(_ e: io_registry_entry_t, _ key: String) -> AnyObject? {
    IORegistryEntryCreateCFProperty(e, key as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue()
}

func ioName(_ e: io_registry_entry_t) -> String {
    let buf = UnsafeMutablePointer<CChar>.allocate(capacity: 128)
    defer { buf.deallocate() }
    buf.initialize(repeating: 0, count: 128)
    guard IORegistryEntryGetName(e, buf) == KERN_SUCCESS else { return "" }
    return String(cString: buf)
}

/// A display framebuffer from the IORegistry with its EDID identity and (for external ones) the DDC service.
struct Framebuffer {
    var productID: Int?
    var serialNumber: Int?
    var alnum: String?
    var name: String?
    var av: CFTypeRef?

    /// The protocol key: the EDID alphanumeric serial (same string the Windows agent reports).
    var serial: String? {
        if let a = alnum, !a.isEmpty { return a }
        return serialNumber.map { String($0) }
    }
}

/// Walk the service plane: each AppleCLCD2 / IOMobileFramebufferShim (carries DisplayAttributes) is followed by
/// its DCPAVServiceProxy (the I2C/DDC channel). Same pairing as m1ddc / MonitorControl.
func framebuffers() -> [Framebuffer] {
    var out: [Framebuffer] = []
    let root = IORegistryGetRootEntry(kIOMainPortDefault)
    defer { IOObjectRelease(root) }
    var iter: io_iterator_t = 0
    guard IORegistryEntryCreateIterator(root, kIOServicePlane, IOOptionBits(kIORegistryIterateRecursively),
                                        &iter) == KERN_SUCCESS else { return out }
    defer { IOObjectRelease(iter) }
    var pending: Framebuffer?
    while true {
        let e = IOIteratorNext(iter)
        if e == 0 { break }
        defer { IOObjectRelease(e) }
        let name = ioName(e)
        if name == "AppleCLCD2" || name == "IOMobileFramebufferShim" {
            if let p = pending { out.append(p) }
            var fb = Framebuffer()
            if let attrs = ioProp(e, "DisplayAttributes") as? [String: Any],
               let pa = attrs["ProductAttributes"] as? [String: Any] {
                fb.productID = (pa["ProductID"] as? NSNumber)?.intValue
                fb.serialNumber = (pa["SerialNumber"] as? NSNumber)?.intValue
                fb.alnum = pa["AlphanumericSerialNumber"] as? String
                fb.name = pa["ProductName"] as? String
            }
            pending = fb
        } else if name == "DCPAVServiceProxy" {
            guard var fb = pending else { continue }
            pending = nil
            if (ioProp(e, "Location") as? String) == "External", let create = DDC.create {
                fb.av = create(kCFAllocatorDefault, e)?.takeRetainedValue()
            }
            out.append(fb)
        }
    }
    if let p = pending { out.append(p) }
    return out.filter { $0.productID != nil }
}

// MARK: - DDC/CI

enum DDC {
    typealias CreateFn = @convention(c) (CFAllocator?, io_service_t) -> Unmanaged<CFTypeRef>?
    typealias I2CFn = @convention(c) (CFTypeRef, UInt32, UInt32, UnsafeMutableRawPointer, UInt32) -> IOReturn

    private static let lib = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_NOW)
    private static func sym<T>(_ name: String, _: T.Type) -> T? {
        guard let lib = lib, let p = dlsym(lib, name) else { return nil }
        return unsafeBitCast(p, to: T.self)
    }

    static let create = sym("IOAVServiceCreateWithService", CreateFn.self)
    static let readI2C = sym("IOAVServiceReadI2C", I2CFn.self)
    static let writeI2C = sym("IOAVServiceWriteI2C", I2CFn.self)
    static var available: Bool { create != nil && readI2C != nil && writeI2C != nil }

    private static let chip: UInt32 = 0x37
    private static let host: UInt32 = 0x51

    private static func checksum(_ bytes: [UInt8]) -> UInt8 {
        bytes.reduce(UInt8(0x6E ^ 0x51)) { $0 ^ $1 }
    }

    private static func write(_ svc: CFTypeRef, _ body: [UInt8]) -> Bool {
        guard let w = writeI2C else { return false }
        var pkt = body + [checksum(body)]
        let rc = pkt.withUnsafeMutableBytes { w(svc, chip, host, $0.baseAddress!, UInt32($0.count)) }
        return rc == kIOReturnSuccess
    }

    /// Set VCP feature. Written twice (some monitors drop the first write), like m1ddc.
    static func setVCP(_ svc: CFTypeRef, _ code: UInt8, _ value: UInt16) -> Bool {
        let body: [UInt8] = [0x84, 0x03, code, UInt8(value >> 8), UInt8(value & 0xFF)]
        var ok = false
        for _ in 0..<2 {
            usleep(10_000)
            if write(svc, body) { ok = true }
        }
        return ok
    }

    /// Raw Get VCP reply bytes (for the `ddc` debug command), nil if the I2C calls fail.
    static func rawGetVCP(_ svc: CFTypeRef, _ code: UInt8, wait: useconds_t = 40_000) -> [UInt8]? {
        guard let r = readI2C, write(svc, [0x82, 0x01, code]) else { return nil }
        usleep(wait)
        var buf = [UInt8](repeating: 0, count: 12)
        let rc = buf.withUnsafeMutableBytes { r(svc, chip, host, $0.baseAddress!, UInt32($0.count)) }
        return rc == kIOReturnSuccess ? buf : nil
    }

    /// Current and maximum value of a VCP feature, or nil.
    static func getVCP(_ svc: CFTypeRef, _ code: UInt8) -> (cur: UInt16, max: UInt16)? {
        for attempt in 0..<3 {
            if let b = rawGetVCP(svc, code, wait: attempt == 0 ? 40_000 : 80_000) {
                // reply: [src 0x6E] len 0x88, 0x02 (reply opcode), result, vcp, type, maxH, maxL, curH, curL, chk
                for i in 0..<(b.count - 7) where b[i] == 0x02 && b[i + 1] == 0x00 && b[i + 2] == code {
                    return (UInt16(b[i + 6]) << 8 | UInt16(b[i + 7]), UInt16(b[i + 4]) << 8 | UInt16(b[i + 5]))
                }
            }
            usleep(50_000)
        }
        return nil
    }

    /// VCP 0x60 (input source). Only the low byte is the input code.
    static func readInput(_ svc: CFTypeRef) -> Int? {
        getVCP(svc, 0x60).map { Int($0.cur & 0xFF) }
    }
}

// MARK: - CoreGraphics

func onlineDisplayIDs() -> [CGDirectDisplayID] {
    var n: UInt32 = 0
    guard CGGetOnlineDisplayList(0, nil, &n) == .success, n > 0 else { return [] }
    var ids = [CGDirectDisplayID](repeating: 0, count: Int(n))
    guard CGGetOnlineDisplayList(n, &ids, &n) == .success else { return [] }
    return Array(ids.prefix(Int(n)))
}

typealias ConfigureEnabledFn = @convention(c) (CGDisplayConfigRef?, CGDirectDisplayID, Bool) -> CGError

let configureDisplayEnabled: ConfigureEnabledFn? = {
    let candidates = [
        ("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics", "CGSConfigureDisplayEnabled"),
        ("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", "SLSConfigureDisplayEnabled"),
    ]
    for (path, name) in candidates {
        if let h = dlopen(path, RTLD_NOW), let s = dlsym(h, name) {
            return unsafeBitCast(s, to: ConfigureEnabledFn.self)
        }
    }
    return nil
}()

// MARK: - USB hot-plug

/// Calls onChange (on `queue`) whenever a USB device appears or goes away.
final class UsbWatcher {
    private var port: IONotificationPortRef?
    private var iterators: [io_iterator_t] = []
    private let onChange: () -> Void

    init?(queue: DispatchQueue, onChange: @escaping () -> Void) {
        self.onChange = onChange
        guard let port = IONotificationPortCreate(kIOMainPortDefault) else { return nil }
        self.port = port
        IONotificationPortSetDispatchQueue(port, queue)
        let ctx = Unmanaged.passUnretained(self).toOpaque()
        let cb: IOServiceMatchingCallback = { refcon, iter in
            UsbWatcher.drain(iter)  // re-arms the notification
            guard let refcon = refcon else { return }
            Unmanaged<UsbWatcher>.fromOpaque(refcon).takeUnretainedValue().onChange()
        }
        for type in [kIOFirstMatchNotification, kIOTerminatedNotification] {
            var it: io_iterator_t = 0
            if IOServiceAddMatchingNotification(port, type, IOServiceMatching("IOUSBHostDevice"), cb, ctx, &it)
                == KERN_SUCCESS {
                UsbWatcher.drain(it)  // the devices already present; also arms the notification
                iterators.append(it)
            }
        }
        if iterators.isEmpty { return nil }
    }

    private static func drain(_ it: io_iterator_t) {
        while true {
            let e = IOIteratorNext(it)
            if e == 0 { break }
            IOObjectRelease(e)
        }
    }
}

// MARK: - platform

struct Disp {
    let id: CGDirectDisplayID
    let serial: String
    let name: String
    let av: CFTypeRef?
}

/// Not thread-safe: the agent calls it from one serial queue.
final class MacPlatform {
    private var modes: [String: CGDisplayMode] = [:]  // serial -> mode before disable (memory only)

    var caps: [String: Any] {
        ["ddc": DDC.available, "displayToggle": configureDisplayEnabled != nil, "hotkey": false]
    }

    private func knownIDs() -> [String: [Any]] {
        (readJSON("display-ids-mac.json") as? [String: [Any]]) ?? [:]
    }

    private func knownName(_ k: [Any]?, _ fallback: String) -> String {
        guard let k = k, k.count > 1, let n = k[1] as? String else { return fallback }
        return n
    }

    /// Online external displays with their EDID serial (CG display matched to the IORegistry by product id +
    /// numeric serial).
    func displays() -> [Disp] {
        let fbs = framebuffers()
        var known = knownIDs()
        var res: [Disp] = []
        for did in onlineDisplayIDs() where CGDisplayIsBuiltin(did) == 0 {
            let vendor = CGDisplayVendorNumber(did), model = CGDisplayModelNumber(did), num = CGDisplaySerialNumber(did)
            let cands = fbs.filter { $0.productID == Int(model) }
            let exact = cands.filter { $0.serialNumber == Int(num) }
            let pick = exact.first ?? (cands.count == 1 ? cands.first : nil)
            var serial = String(format: "%04X%04X-%u", vendor, model, num)
            var name = String(format: "%04X:%04X", vendor, model)
            if let p = pick, let s = p.serial, !s.isEmpty {
                serial = s
                if let n = p.name, !n.isEmpty { name = n }
            }
            res.append(Disp(id: did, serial: serial, name: name, av: pick?.av))
            known[serial] = [Int(did), name]
        }
        writeJSON(known, "display-ids-mac.json")
        return res
    }

    func find(_ serial: String) throws -> Disp {
        if let d = displays().first(where: { $0.serial == serial }) { return d }
        // a display we disabled drops out of the online list: use its remembered id
        if let k = knownIDs()[serial], let id = (k.first as? NSNumber)?.uint32Value {
            let av = framebuffers().first(where: { $0.serial == serial })?.av
            return Disp(id: id, serial: serial, name: knownName(k, serial), av: av)
        }
        throw PlatformError("display_not_found", serial)
    }

    private func disabled() -> Set<String> {
        Set((readJSON("disabled-mac.json") as? [String]) ?? [])
    }

    private func markDisabled(_ serial: String, _ on: Bool) {
        var d = disabled()
        if on { d.insert(serial) } else { d.remove(serial) }
        writeJSON(d.sorted(), "disabled-mac.json")
    }

    func listDisplays(readInputs: Bool) -> [DisplayInfo] {
        var out: [DisplayInfo] = []
        for d in displays() {
            let active = CGDisplayIsActive(d.id) != 0
            var inp: Int?
            if readInputs && active, let av = d.av { inp = DDC.readInput(av) }
            out.append(DisplayInfo(serial: d.serial, name: d.name, attached: true, enabled: active, input: inp))
        }
        // A display we disabled is gone from the online list. Keep reporting it (attached, disabled) so the panel
        // knows this Mac can bring it back. Only while docked: an undocked MacBook must not claim the monitors.
        if !out.isEmpty {
            let seen = Set(out.map { $0.serial })
            let known = knownIDs()
            for s in disabled().subtracting(seen).sorted() {
                if let k = known[s] {
                    out.append(DisplayInfo(serial: s, name: knownName(k, s), attached: true, enabled: false, input: nil))
                }
            }
        }
        return out
    }

    // MARK: DDC

    func getInput(_ serial: String) -> Int? {
        guard let d = try? find(serial), let av = d.av else { return nil }
        return DDC.readInput(av)
    }

    func setInput(_ serial: String, _ value: Int) throws {
        guard DDC.available else { throw PlatformError("ddc_failed", "IOAVService API not available") }
        let d = try find(serial)
        guard let av = d.av else { throw PlatformError("ddc_failed", "no DDC service for \(d.name)") }
        guard DDC.setVCP(av, 0x60, UInt16(clamping: value)) else {
            throw PlatformError("ddc_failed", "IOAVServiceWriteI2C failed for \(d.name)")
        }
    }

    // MARK: enable / disable

    private func setEnabled(_ id: CGDirectDisplayID, _ on: Bool) throws {
        guard let fn = configureDisplayEnabled else {
            throw PlatformError("topology_failed", "CGSConfigureDisplayEnabled not available")
        }
        var cfg: CGDisplayConfigRef?
        guard CGBeginDisplayConfiguration(&cfg) == .success else {
            throw PlatformError("topology_failed", "CGBeginDisplayConfiguration failed")
        }
        let err = fn(cfg, id, on)
        guard err == .success else {
            _ = CGCancelDisplayConfiguration(cfg)
            throw PlatformError("topology_failed", "CGSConfigureDisplayEnabled error \(err.rawValue)")
        }
        let c = CGCompleteDisplayConfiguration(cfg, .forSession)
        guard c == .success else {
            throw PlatformError("topology_failed", "CGCompleteDisplayConfiguration error \(c.rawValue)")
        }
    }

    private func waitActive(_ id: CGDirectDisplayID, _ want: Bool, timeout: Double = 6) -> Bool {
        let end = Date().addingTimeInterval(timeout)
        while Date() < end {
            if (CGDisplayIsActive(id) != 0) == want { return true }
            Thread.sleep(forTimeInterval: 0.25)
        }
        return false
    }

    func disableDisplay(_ serial: String) throws {
        let d = try find(serial)
        if CGDisplayIsActive(d.id) == 0 { return }
        if onlineDisplayIDs().filter({ CGDisplayIsActive($0) != 0 }).count <= 1 {
            throw PlatformError("last_display", serial)
        }
        let b = CGDisplayBounds(d.id)
        var origins = (readJSON("topology-mac.json") as? [String: [Int]]) ?? [:]
        origins[serial] = [Int(b.origin.x), Int(b.origin.y)]
        writeJSON(origins, "topology-mac.json")
        modes[serial] = CGDisplayCopyDisplayMode(d.id)
        try setEnabled(d.id, false)
        guard waitActive(d.id, false) else { throw PlatformError("topology_failed", "display still active") }
        markDisabled(serial, true)
    }

    func enableDisplay(_ serial: String) throws {
        let d = try find(serial)
        if CGDisplayIsActive(d.id) == 0 {
            try setEnabled(d.id, true)
            guard waitActive(d.id, true) else { throw PlatformError("topology_failed", "display did not come back") }
            Thread.sleep(forTimeInterval: 1)  // let WindowServer settle before moving it
        }
        markDisabled(serial, false)
        restoreLayout(d.id, serial)
    }

    private func restoreLayout(_ id: CGDirectDisplayID, _ serial: String) {
        let origin = (readJSON("topology-mac.json") as? [String: [Int]])?[serial]
        let mode = modes[serial]
        if origin == nil && mode == nil { return }
        var cfg: CGDisplayConfigRef?
        guard CGBeginDisplayConfiguration(&cfg) == .success else { return }
        if let mode = mode {
            let cur = CGDisplayCopyDisplayMode(id)
            let same = cur.map {
                $0.width == mode.width && $0.height == mode.height && $0.refreshRate == mode.refreshRate
            } ?? false
            if !same { _ = CGConfigureDisplayWithDisplayMode(cfg, id, mode, nil) }
        }
        if let o = origin, o.count == 2 { _ = CGConfigureDisplayOrigin(cfg, id, Int32(o[0]), Int32(o[1])) }
        if CGCompleteDisplayConfiguration(cfg, .forSession) != .success {
            Log.warn("layout restore failed for \(serial)")
        }
    }

    // MARK: USB

    func usbVendorIDs() -> Set<String> {
        var vids = Set<String>()
        var iter: io_iterator_t = 0
        guard IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOUSBHostDevice"), &iter)
                == KERN_SUCCESS else { return vids }
        defer { IOObjectRelease(iter) }
        while true {
            let e = IOIteratorNext(iter)
            if e == 0 { break }
            if let v = ioProp(e, "idVendor") as? NSNumber { vids.insert(String(format: "%04X", v.intValue)) }
            IOObjectRelease(e)
        }
        return vids
    }
}
