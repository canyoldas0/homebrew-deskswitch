# Homebrew formula for the DeskSwitch macOS agent. This repository doubles as the tap:
#   brew tap canyoldas0/deskswitch https://github.com/canyoldas0/deck-controller-mac
#   brew install deskswitch
# New release: tag vX.Y.Z, then update `tag:` and `revision:` below (revision = the tag's commit).
class Deskswitch < Formula
  desc "DeskSwitch agent: switches monitors between Mac and PC on command from the panel"
  homepage "https://github.com/canyoldas0/deck-controller-mac"
  url "https://github.com/canyoldas0/deck-controller-mac.git",
      tag:      "v0.1.0",
      revision: "b6c20390addb5e2ad55eaeef505341d97fc4d1b5"
  head "https://github.com/canyoldas0/deck-controller-mac.git", branch: "main"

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
    (bin/"deskswitch-agent").write <<~SH
      #!/bin/bash
      exec "#{opt_libexec}/bin/python" -m deskswitch_agent.app "$@"
    SH
    (bin/"deskswitch").write <<~SH
      #!/bin/bash
      exec "#{opt_libexec}/bin/python" -m deskswitch_agent "$@"
    SH
  end

  def caveats
    <<~EOS
      Start the menu-bar agent:
        deskswitch-agent &
      then choose "Oturum açılınca başlat" from its menu-bar icon to start it at every login.

      Check the displays and DDC from a terminal:
        deskswitch status
    EOS
  end

  test do
    assert_match "status", shell_output("#{bin}/deskswitch --help")
  end
end
