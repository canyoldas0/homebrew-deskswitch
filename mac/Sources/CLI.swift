// `deskswitch <command>`: check displays and DDC from a terminal without the panel.
import CoreGraphics
import Foundation

enum CLI {
    static let commands: Set<String> = ["status", "set-input", "disable", "enable", "ddc", "help", "--help", "-h",
                                        "version", "--version"]

    static let usage = """
        DeskSwitch \(agentVersion)
        usage: deskswitch <command>
          status                       external displays (EDID serial, enabled, input) and KVM USB devices
          set-input <serial> <value>   switch a monitor's input via DDC (VCP 0x60, decimal)
          disable <serial>             remove a display from the desktop
          enable <serial>              bring it back
          ddc                          DDC debug: framebuffers and raw input replies
          version
        The menu-bar agent: deskswitch-agent
        """

    static func run(_ a: [String]) -> Int32 {
        Log.echo = true
        defer { Log.flush() }
        let p = MacPlatform()
        do {
            switch a[0] {
            case "status":
                let ds = p.listDisplays(readInputs: true)
                if ds.isEmpty { print("no external displays") }
                for d in ds {
                    print("\(d.serial)  \(d.name)  enabled=\(d.enabled)  input=\(d.input.map { String($0) } ?? "-")")
                }
                let vids = p.usbVendorIDs()
                let cfg = Config.load()
                let kvm = cfg.kvmMarkers.filter { vids.contains($0.vid) }.map { $0.name }
                print("KVM here: \(!kvm.isEmpty) \(kvm)")
                print("DDC: \(DDC.available)  display toggle: \(configureDisplayEnabled != nil)")
            case "set-input":
                guard a.count == 3, let v = Int(a[2]) else { return fail() }
                try p.setInput(a[1], v)
                Thread.sleep(forTimeInterval: 3)
                print("ok, input now \(p.getInput(a[1]).map { String($0) } ?? "unreadable")")
            case "disable":
                guard a.count == 2 else { return fail() }
                try p.disableDisplay(a[1])
                print("ok")
            case "enable":
                guard a.count == 2 else { return fail() }
                try p.enableDisplay(a[1])
                print("ok")
            case "ddc":
                for id in onlineDisplayIDs() {
                    print(String(format: "CG display %u: vendor %04X model %04X serial %u builtin %d active %d", id,
                                 CGDisplayVendorNumber(id), CGDisplayModelNumber(id), CGDisplaySerialNumber(id),
                                 CGDisplayIsBuiltin(id), CGDisplayIsActive(id)))
                }
                for fb in framebuffers() {
                    var line = "framebuffer product \(fb.productID ?? -1) serial \(fb.serial ?? "-") " +
                        "\"\(fb.name ?? "")\" ddc=\(fb.av != nil)"
                    if let av = fb.av {
                        let raw = DDC.rawGetVCP(av, 0x60).map { $0.map { String(format: "%02X", $0) }.joined(separator: " ") }
                        line += " raw60=[\(raw ?? "read failed")] input=\(DDC.readInput(av).map { String($0) } ?? "-")"
                    }
                    print(line)
                }
            case "version", "--version":
                print(agentVersion)
            default:
                print(usage)
            }
        } catch {
            print("error: \(error)")
            return 1
        }
        return 0
    }

    private static func fail() -> Int32 {
        print(usage)
        return 2
    }
}
