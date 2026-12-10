# Homebrew formula for the DeskSwitch macOS agent. This repository doubles as the tap:
#   brew install canyoldas0/deskswitch/deskswitch   (this repo is the tap: github.com/canyoldas0/homebrew-deskswitch)
# New release: tag vX.Y.Z, then update `tag:` and `revision:` below (revision = the tag's commit), and drop
# the formula `revision N` line.
class Deskswitch < Formula
  desc "DeskSwitch agent: switches monitors between Mac and PC on command from the panel"
  homepage "https://github.com/canyoldas0/homebrew-deskswitch"
  url "https://github.com/canyoldas0/homebrew-deskswitch.git",
      tag:      "v0.1.2",
      revision: "df1242f55ad51c85cfc74caf8c998fe0a79ed9bf"
  revision 1 # bump when only this file changes (reset to 0 with a new tag)
  head "https://github.com/canyoldas0/homebrew-deskswitch.git", branch: "main"

  depends_on arch: :arm64 # m1ddc (DDC/CI) only works on Apple Silicon
  depends_on "m1ddc"
  depends_on :macos
  depends_on "python@3.13"

  def install
    python = Formula["python@3.13"]
    system python.opt_bin/"python3.13", "-m", "venv", libexec
    # keep the venv working across python@3.13 patch upgrades: point it at the stable opt path
    inreplace libexec/"pyvenv.cfg", python.prefix.realpath.to_s, python.opt_prefix.to_s, audit_result: false
    system libexec/"bin/pip", "install", "--no-cache-dir", "#{buildpath}/agent[tray,macos]"

    # stable launchers under opt/ (the LaunchAgent written by "Oturum açılınca başlat" points here)
    # From a terminal it detaches (survives closing the window); under launchd (no tty) it stays in the
    # foreground, as launchd expects.
    (bin/"deskswitch-agent").write <<~SH
      #!/bin/bash
      if [ -t 0 ] || [ -t 1 ]; then
        nohup "#{opt_libexec}/bin/python" -m deskswitch_agent.app "$@" >/dev/null 2>&1 &
        echo "DeskSwitch agent started in the background (menu-bar icon)."
        echo "Log: ~/Library/Application Support/DeskSwitch/agent.log"
        exit 0
      fi
      exec "#{opt_libexec}/bin/python" -m deskswitch_agent.app "$@"
    SH
    (bin/"deskswitch").write <<~SH
      #!/bin/bash
      exec "#{opt_libexec}/bin/python" -m deskswitch_agent "$@"
    SH
  end

  def caveats
    <<~EOS
      Start the menu-bar agent (it keeps running after the terminal is closed):
        deskswitch-agent
      then choose "Oturum açılınca başlat" from its menu-bar icon to start it at every login.

      Check the displays and DDC from a terminal:
        deskswitch status
    EOS
  end

  test do
    assert_match "status", shell_output("#{bin}/deskswitch --help")
  end
end
