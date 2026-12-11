// DeskSwitch macOS agent: menu-bar app, or a small CLI when started with a command (see CLI.usage).
import AppKit

let cliArgs = Array(CommandLine.arguments.dropFirst())
if let first = cliArgs.first, CLI.commands.contains(first) {
    exit(CLI.run(cliArgs))
}

Log.open()
let restarting = cliArgs.contains("--restart")
guard let instanceLock = acquireInstanceLock(wait: restarting ? 15 : 0) else {
    Log.info("another instance is already running (pid \(getpid())); exiting")
    Log.flush()
    exit(0)
}
Log.info("DeskSwitch agent \(agentVersion) starting (pid \(getpid()), \(Bundle.main.bundlePath))")

let config = Config.load()
if let i = cliArgs.firstIndex(of: "--server"), i + 1 < cliArgs.count {
    config.server = cliArgs[i + 1]  // one-off override for testing; not saved
}
let agent = Agent(cfg: config, platform: MacPlatform())
let app = NSApplication.shared
let appDelegate = AppDelegate(agent: agent)
app.delegate = appDelegate
app.setActivationPolicy(.accessory)  // menu bar only: no Dock icon, not in Cmd-Tab
app.run()
_ = instanceLock
