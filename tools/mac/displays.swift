// Display probe for macOS — run with:  swift displays.swift <command>
//   list                     list online displays (id, vendor/model/serial, bounds, mode, active/main)
//   disable <id> [secs]      software-disable display <id>, wait <secs> (default 10), re-enable and restore mode+origin
//   enable <id>              re-enable a display (recovery if a test was interrupted)
//
// Disable uses the private CoreGraphics call CGSConfigureDisplayEnabled (same as BetterDisplay / DisableMonitor).
// Config is applied "for session" only, so logging out also restores everything.

import CoreGraphics
import Foundation

typealias CGSConfigureDisplayEnabledFn = @convention(c) (CGDisplayConfigRef?, CGDirectDisplayID, Bool) -> CGError

func loadPrivate() -> CGSConfigureDisplayEnabledFn? {
    let handle = dlopen(nil, RTLD_NOW)
    for name in ["CGSConfigureDisplayEnabled", "SLSConfigureDisplayEnabled"] {
        if let sym = dlsym(handle, name) {
            print("using private symbol \(name)")
            return unsafeBitCast(sym, to: CGSConfigureDisplayEnabledFn.self)
        }
    }
    return nil
}

func onlineDisplays() -> [CGDirectDisplayID] {
    var count: UInt32 = 0
    CGGetOnlineDisplayList(0, nil, &count)
    var ids = [CGDirectDisplayID](repeating: 0, count: Int(count))
    CGGetOnlineDisplayList(count, &ids, &count)
    return Array(ids.prefix(Int(count)))
}

func describe(_ id: CGDirectDisplayID) -> String {
    let b = CGDisplayBounds(id)
    var mode = "-"
    if let m = CGDisplayCopyDisplayMode(id) {
        mode = "\(m.width)x\(m.height) (px \(m.pixelWidth)x\(m.pixelHeight)) @\(m.refreshRate)Hz"
    }
    let vendor = String(format: "0x%04X", CGDisplayVendorNumber(id))
    let model = String(format: "0x%04X", CGDisplayModelNumber(id))
    return "id=\(id) vendor=\(vendor) model=\(model) serial=\(CGDisplaySerialNumber(id)) " +
        "builtin=\(CGDisplayIsBuiltin(id) != 0) active=\(CGDisplayIsActive(id) != 0) main=\(CGDisplayIsMain(id) != 0) " +
        "online=\(CGDisplayIsOnline(id) != 0) origin=(\(Int(b.origin.x)),\(Int(b.origin.y))) mode=\(mode)"
}

func setEnabled(_ fn: CGSConfigureDisplayEnabledFn, _ id: CGDirectDisplayID, _ on: Bool) -> Bool {
    var cfg: CGDisplayConfigRef?
    guard CGBeginDisplayConfiguration(&cfg) == .success else { print("begin failed"); return false }
    let err = fn(cfg, id, on)
    guard err == .success else { print("CGSConfigureDisplayEnabled(\(on)) error \(err.rawValue)"); CGCancelDisplayConfiguration(cfg); return false }
    let c = CGCompleteDisplayConfiguration(cfg, .forSession)
    print("set enabled=\(on) -> \(c == .success ? "ok" : "error \(c.rawValue)")")
    return c == .success
}

func restore(_ id: CGDirectDisplayID, mode: CGDisplayMode?, origin: CGPoint) {
    var cfg: CGDisplayConfigRef?
    guard CGBeginDisplayConfiguration(&cfg) == .success else { return }
    if let mode = mode { CGConfigureDisplayWithDisplayMode(cfg, id, mode, nil) }
    CGConfigureDisplayOrigin(cfg, id, Int32(origin.x), Int32(origin.y))
    let c = CGCompleteDisplayConfiguration(cfg, .forSession)
    print("restore mode+origin -> \(c == .success ? "ok" : "error \(c.rawValue)")")
}

let args = CommandLine.arguments.dropFirst()
switch args.first {
case "list", nil:
    for id in onlineDisplays() { print(describe(id)) }

case "disable":
    guard let s = args.dropFirst().first, let id = UInt32(s) else { print("usage: disable <id> [secs]"); exit(1) }
    let secs = args.dropFirst(2).first.flatMap { UInt32($0) } ?? 10
    guard let fn = loadPrivate() else { print("private API not found"); exit(2) }
    let active = onlineDisplays().filter { CGDisplayIsActive($0) != 0 }
    if active.count <= 1 { print("refusing: this is the only active display"); exit(3) }
    let mode = CGDisplayCopyDisplayMode(id)
    let origin = CGDisplayBounds(id).origin
    print("before: \(describe(id))")
    guard setEnabled(fn, id, false) else { exit(4) }
    sleep(2)
    print("--- displays while disabled ---")
    for d in onlineDisplays() { print(describe(d)) }
    print("waiting \(secs)s (check: cursor can't reach the screen, windows moved)…")
    sleep(secs)
    _ = setEnabled(fn, id, true)
    sleep(3)
    restore(id, mode: mode, origin: origin)
    sleep(1)
    print("after: \(describe(id))")

case "enable":
    guard let s = args.dropFirst().first, let id = UInt32(s), let fn = loadPrivate() else { print("usage: enable <id>"); exit(1) }
    _ = setEnabled(fn, id, true)

default:
    print("commands: list | disable <id> [secs] | enable <id>")
}
