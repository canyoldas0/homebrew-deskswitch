"""Agent core: WebSocket client to the panel, command execution, status reporting. Platform-independent."""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import websockets

from . import PROTO_VERSION, __version__
from .config import Config, data_dir
from .platform import DisplayInfo, Platform, PlatformError

log = logging.getLogger(__name__)

INPUT_VERIFY_TIMEOUT = 12.0
INPUT_RETRY_TIMEOUT = 5.0
INPUT_VERIFY_INTERVAL = 0.5
BACKOFF_MAX = 10.0
USB_SETTLE = 0.4  # a KVM switch moves several devices at once: report after the burst of hot-plug events


class Agent:
    def __init__(self, cfg: Config, platform: Platform, state_dir: Path | None = None):
        self.cfg = cfg
        self.p = platform
        self._ip_file = (state_dir or data_dir()) / "panel_ip.txt"  # last address the panel name resolved to
        self.role: str | None = None
        self.panel_state: dict | None = None
        self.connected = asyncio.Event()
        self._ws: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._cmds: asyncio.Queue[dict] = asyncio.Queue()
        self._last_status: dict | None = None
        self._last_inputs: dict[str, int | None] = {}
        self._stop = asyncio.Event()
        self._kick = asyncio.Event()  # "reconnect now" from the menu
        self.last_error = ""          # why the last connection attempt failed / dropped (shown in the menu)
        self._usb_timer: asyncio.TimerHandle | None = None

    # ---- public ----------------------------------------------------------------------------------

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        try:
            self.p.start_hotkeys(self.cfg.hotkeys, self._on_hotkey_threadsafe)
        except Exception:
            log.exception("hotkeys unavailable")
        try:
            if self.p.watch_usb(self._on_usb_threadsafe):
                log.info("watching USB hot-plug events")
        except Exception:
            log.exception("USB hot-plug events unavailable; relying on the %.0fs poll", self.cfg.poll_interval)
        backoff = 1.0
        use_fallback = False
        while not self._stop.is_set():
            try:
                url = (self._fallback_url() if use_fallback else None) or await self._resolve(self.cfg.server)
                async with websockets.connect(url, ping_interval=None, open_timeout=5,
                                              close_timeout=2) as ws:
                    backoff = 1.0
                    if not use_fallback:
                        self._remember_ip(ws)
                    await self._session(ws)
            except socket.gaierror as e:
                # the panel's .local name did not resolve (mDNS hiccup): try the last known address right away
                log.info("panel connection: %s", e)
                self.last_error = str(e)
                if not use_fallback and self._fallback_url():
                    log.info("trying last known panel address %s", self._fallback_url())
                    use_fallback = True
                    continue
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as e:
                log.info("panel connection: %s", e)
                self.last_error = str(e) or type(e).__name__
            finally:
                self._ws = None
                self.connected.clear()
            use_fallback = False  # next round: the name first again
            if self._stop.is_set():
                break
            log.info("reconnecting in %.0fs", backoff)
            if await self._pause(backoff):
                backoff = 1.0  # reconnect requested: start over
            else:
                backoff = min(backoff * 2, BACKOFF_MAX)

    async def _pause(self, secs: float) -> bool:
        """Sleep, waking early on stop or a reconnect request. Returns True if a reconnect was requested."""
        waits = [asyncio.ensure_future(self._stop.wait()), asyncio.ensure_future(self._kick.wait())]
        try:
            await asyncio.wait(waits, timeout=secs, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for w in waits:
                w.cancel()
        kicked = self._kick.is_set()
        self._kick.clear()
        return kicked

    def reconnect(self) -> None:
        """Thread-safe: drop the current connection (if any) and connect again right away."""
        def go():
            log.info("reconnect requested")
            self._kick.set()
            if self._ws is not None:
                asyncio.ensure_future(self._ws.close())
        if self._loop:
            self._loop.call_soon_threadsafe(go)

    @staticmethod
    async def _resolve(url: str) -> str:
        """Resolve a .local panel name over IPv4 only. The panel answers mDNS A queries but not AAAA, and on macOS
        a plain getaddrinfo() (A + AAAA) for it fails with EAI_NONAME even though `dns-sd -G v4` finds it."""
        parts = urlsplit(url)
        host = parts.hostname or ""
        if not host.endswith(".local"):
            return url
        infos = await asyncio.get_running_loop().getaddrinfo(host, parts.port or 80, family=socket.AF_INET,
                                                             type=socket.SOCK_STREAM)
        ip = infos[0][4][0]
        return urlunsplit(parts._replace(netloc=f"{ip}:{parts.port}" if parts.port else ip))

    def _remember_ip(self, ws) -> None:
        try:
            ip = ws.remote_address[0]
            if ip and (not self._ip_file.exists() or self._ip_file.read_text().strip() != ip):
                self._ip_file.write_text(ip)
        except Exception:
            log.debug("could not remember the panel address", exc_info=True)

    def _fallback_url(self) -> str | None:
        try:
            ip = self._ip_file.read_text().strip()
        except OSError:
            return None
        parts = urlsplit(self.cfg.server)
        if not ip or not parts.hostname or parts.hostname == ip:
            return None
        host = f"[{ip}]" if ":" in ip else ip
        netloc = f"{host}:{parts.port}" if parts.port else host
        return urlunsplit(parts._replace(netloc=netloc))

    def stop(self) -> None:
        """Call from the agent's event loop (use loop.call_soon_threadsafe from other threads)."""
        self._stop.set()
        self.p.stop()
        if self._ws is not None:
            try:
                asyncio.ensure_future(self._ws.close())
            except RuntimeError:  # no running loop
                pass

    def send_event(self, action: str, source: str = "hotkey") -> None:
        """Thread-safe: forward a user action to the panel."""
        msg: dict[str, Any] = {"t": "event", "name": source}
        if action.startswith("preset:"):
            msg.update(action="preset", preset=action.split(":", 1)[1])
        else:
            msg["action"] = action
        if self._loop:
            asyncio.run_coroutine_threadsafe(self._send(msg), self._loop)

    # ---- session ---------------------------------------------------------------------------------

    async def _session(self, ws) -> None:
        self._ws = ws
        self._last_status = None
        await self._send({"t": "hello", "proto": PROTO_VERSION, "agentId": self.cfg.agent_id,
                          "host": socket.gethostname(), "os": self.p.os_name, "version": __version__,
                          "caps": self.p.caps})
        await self._send_status(read_inputs=True, force=True)
        self.connected.set()
        self.last_error = ""
        log.info("connected to %s", self.cfg.server)
        tasks = [asyncio.create_task(c) for c in (self._reader(ws), self._pinger(), self._status_loop(),
                                                    self._worker())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for t in done:
                if t.exception():
                    raise t.exception()
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            # drop commands that were queued for this session; the panel will re-issue
            while not self._cmds.empty():
                self._cmds.get_nowait()

    async def _send(self, msg: dict) -> None:
        ws = self._ws
        if ws is None:
            return
        try:
            await ws.send(json.dumps(msg, separators=(",", ":")))
        except websockets.ConnectionClosed:
            pass

    async def _reader(self, ws) -> None:
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except ValueError:
                log.warning("bad json from panel: %r", raw[:200])
                continue
            t = msg.get("t")
            if t == "cmd":
                await self._cmds.put(msg)
            elif t in ("welcome", "role"):
                self.role = msg.get("role")
                log.info("role: %s", self.role)
            elif t == "state":
                self.panel_state = msg
            elif t == "error":
                log.error("panel error: %s", msg)
                if msg.get("error") == "proto_unsupported":
                    self.stop()
            # pong and unknown types are ignored
        raise websockets.ConnectionClosedOK(None, None)

    async def _pinger(self) -> None:
        while True:
            await asyncio.sleep(self.cfg.ping_interval)
            await self._send({"t": "ping"})

    async def _status_loop(self) -> None:
        """Safety net only: USB changes are pushed on hot-plug events, command results push their own status."""
        while True:
            await asyncio.sleep(self.cfg.poll_interval)
            try:
                await self._send_status()
            except Exception:
                log.exception("status poll failed")

    # ---- status ----------------------------------------------------------------------------------

    def _collect_status(self, read_inputs: bool) -> dict:
        displays: list[DisplayInfo] = self.p.list_displays(read_inputs=read_inputs)
        for d in displays:
            if read_inputs and d.input is not None:
                self._last_inputs[d.serial] = d.input
            else:  # not read, or DDC busy right after a switch: report the last known value
                d.input = self._last_inputs.get(d.serial)
        vids = self.p.usb_vendor_ids()
        present = [m["name"] for m in self.cfg.kvm_markers if m["vid"].upper() in vids]
        return {"t": "status", "displays": [d.to_json() for d in displays],
                "usb": {"kvmHere": bool(present), "devices": present}}

    async def _send_status(self, read_inputs: bool = False, force: bool = False) -> None:
        status = await asyncio.to_thread(self._collect_status, read_inputs)
        if force or status != self._last_status:
            self._last_status = status
            await self._send(status)

    # ---- commands --------------------------------------------------------------------------------

    async def _worker(self) -> None:
        while True:
            cmd = await self._cmds.get()
            result = await self.execute(cmd)
            await self._send(result)
            await self._send_status(read_inputs=cmd.get("op") in ("set_input", "get_status"),
                                    force=cmd.get("op") == "get_status")

    async def execute(self, cmd: dict) -> dict:
        cid = cmd.get("id")
        op = cmd.get("op")
        t0 = time.monotonic()
        try:
            if op == "set_input":
                await self._set_input(cmd["serial"], int(cmd["value"]))
            elif op == "display_disable":
                await asyncio.to_thread(self.p.disable_display, cmd["serial"])
            elif op == "display_enable":
                await asyncio.to_thread(self.p.enable_display, cmd["serial"])
            elif op == "get_status":
                pass
            else:
                raise PlatformError("unknown_op", str(op))
        except PlatformError as e:
            log.warning("cmd %s %s failed: %s", cid, op, e)
            res = {"t": "result", "id": cid, "ok": False, "error": e.code}
            if e.detail:
                res["detail"] = e.detail
            return res
        except (KeyError, ValueError, TypeError) as e:
            return {"t": "result", "id": cid, "ok": False, "error": "bad_request", "detail": str(e)}
        except Exception as e:  # unexpected platform failure
            log.exception("cmd %s %s crashed", cid, op)
            return {"t": "result", "id": cid, "ok": False, "error": "internal", "detail": str(e)}
        log.info("cmd %s %s ok (%.1fs)", cid, op, time.monotonic() - t0)
        return {"t": "result", "id": cid, "ok": True}

    async def _set_input(self, serial: str, value: int) -> None:
        # right after display_enable the OS re-enumerates the monitor for a moment: retry briefly
        retry_until = time.monotonic() + INPUT_RETRY_TIMEOUT
        while True:
            try:
                await asyncio.to_thread(self.p.set_input, serial, value)
                break
            except PlatformError as e:
                if e.code not in ("display_not_found", "display_inactive", "ddc_failed") \
                        or time.monotonic() > retry_until:
                    raise
                await asyncio.sleep(0.5)
        # verify; the ASUS takes several seconds to switch. Reads may fail while switching.
        end = time.monotonic() + INPUT_VERIFY_TIMEOUT
        seen: list[int | None] = []
        while time.monotonic() < end:
            await asyncio.sleep(INPUT_VERIFY_INTERVAL)
            cur = await asyncio.to_thread(self.p.get_input, serial)
            if not seen or seen[-1] != cur:
                seen.append(cur)
            if cur == value:
                self._last_inputs[serial] = cur
                return
        log.info("set_input %s=%s readbacks: %s", serial, value, seen)
        if any(s is not None for s in seen):
            raise PlatformError("ddc_timeout", f"input did not become {value} (read {seen})")
        # input not readable back: trust the successful write
        self._last_inputs[serial] = value

    # ---- USB hot-plug ----------------------------------------------------------------------------

    def _on_usb_threadsafe(self) -> None:
        if self._loop:
            self._loop.call_soon_threadsafe(self._usb_changed)

    def _usb_changed(self) -> None:
        if self._usb_timer:
            self._usb_timer.cancel()
        self._usb_timer = self._loop.call_later(USB_SETTLE, self._usb_settled)

    def _usb_settled(self) -> None:
        self._usb_timer = None
        if self._ws is not None:
            asyncio.ensure_future(self._push_usb_status())

    async def _push_usb_status(self) -> None:
        try:
            before = (self._last_status or {}).get("usb")
            await self._send_status()
            after = (self._last_status or {}).get("usb")
            if after != before:
                log.info("USB changed: kvmHere=%s", (after or {}).get("kvmHere"))
        except Exception:
            log.exception("USB status push failed")

    # ---- hotkeys ---------------------------------------------------------------------------------

    def _on_hotkey_threadsafe(self, action: str) -> None:
        log.info("hotkey -> %s", action)
        self.send_event(action, "hotkey")
