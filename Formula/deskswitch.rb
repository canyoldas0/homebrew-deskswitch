# Homebrew formula for the DeskSwitch macOS agent (native Swift menu-bar app). This repository doubles as the tap:
#   brew install canyoldas0/deskswitch/deskswitch   (this repo is the tap: github.com/canyoldas0/homebrew-deskswitch)
# New release: bump mac/VERSION, tag vX.Y.Z, then update `tag:` and `revision:` below (revision = the tag's commit),
# and drop the formula `revision N` line.
class Deskswitch < Formula
  desc "DeskSwitch agent: switches monitors between Mac and PC on command from the panel"
  homepage "https://github.com/canyoldas0/homebrew-deskswitch"
  url "https://github.com/canyoldas0/homebrew-deskswitch.git",
      tag:      "v0.2.0",
      revision: "7df932c67e84d6cdf1b85f57e1e1e122c3a7e0b3"
  head "https://github.com/canyoldas0/homebrew-deskswitch.git", branch: "main"

  depends_on arch: :arm64 # DDC via IOAVService: Apple Silicon only
  depends_on macos: :ventura

  def install
    system "bash", "mac/build.sh", buildpath/"out", version.to_s
    prefix.install buildpath/"out/DeskSwitch.app"
    exe = opt_prefix/"DeskSwitch.app/Contents/MacOS/DeskSwitch"

    # From a terminal: start the app through LaunchServices (detached, survives closing the terminal).
    # Under launchd (the LaunchAgent of "Oturum açılınca başlat" from 0.1.x points here): run in the foreground.
    (bin/"deskswitch-agent").write <<~SH
      #!/bin/bash
      if [ -t 0 ] || [ -t 1 ]; then
        open "#{opt_prefix}/DeskSwitch.app" --args "$@"
        echo "DeskSwitch started (menu-bar icon)."
        echo "Log: ~/Library/Application Support/DeskSwitch/agent.log"
        exit 0
      fi
      exec "#{exe}" "$@"
    SH
    (bin/"deskswitch").write <<~SH
      #!/bin/bash
      exec "#{exe}" "${@:-help}"
    SH
  end

  def caveats
    <<~EOS
      Coming from 0.1.x (Python agent)? Stop it first:
        pkill -f deskswitch_agent

      Start the menu-bar app:
        deskswitch-agent
      Allow "DeskSwitch" when macOS asks for Local Network access, then choose
      "Oturum açılınca başlat" from its menu-bar icon to start it at every login.

      Check the displays and DDC from a terminal:
        deskswitch status
    EOS
  end

  test do
    assert_match "deskswitch", shell_output("#{bin}/deskswitch help")
  end
end
