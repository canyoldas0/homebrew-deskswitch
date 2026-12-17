"""Protocol tests for the agent core against an in-process fake panel and a fake platform."""
from __future__ import annotations

import asyncio
import json

import pytest
import websockets

from deskswitch_agent.config import Config
from deskswitch_agent.core import Agent
from deskswitch_agent.platform import DisplayInfo, Platform, PlatformError
from deskswitch_agent.platform.edid_parse import parse_edid


class FakePlatform(Platform):
    os_name = "windows"

    def __init__(self):
        self.displays = {
            "S7LMQS054402": DisplayInfo("S7LMQS054402", "PG32UCDP", True, True, 15),
            "22210B010697": DisplayInfo("22210B010697", "M27Q X", True, True, 15),
        }
        self.pending_input: dict[str, tuple[int, int]] = {}  # serial -> (value, reads until applied)
        self.vids = {"31E3"}

    def list_displays(self, read_inputs=False):
        return [DisplayInfo(d.serial, d.name, d.attached, d.enabled, d.input if read_inputs else None)
                for d in self.displays.values()]

    def get_input(self, serial):
        if serial in self.pending_input:
            v, n = self.pending_input[serial]
            if n <= 0:
                self.displays[serial].input = v
                del self.pending_input[serial]
            else:
                self.pending_input[serial] = (v, n - 1)
        return self.displays[serial].input

    def set_input(self, serial, value):
        if serial not in self.displays:
            raise PlatformError("display_not_found", serial)
        self.pending_input[serial] = (value, 2)  # becomes visible after a couple of reads (slow monitor)

    def disable_display(self, serial):
        if sum(d.enabled for d in self.displays.values()) <= 1:
            raise PlatformError("last_display", serial)
        self.displays[serial].enabled = False

    def enable_display(self, serial):
        self.displays[serial].enabled = True

    def usb_vendor_ids(self):
        return set(self.vids)

    def start_hotkeys(self, bindings, on_action):
        self.on_action = on_action

    def watch_usb(self, on_change):
        self.on_usb = on_change
        return True


class Panel:
    def __init__(self):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.ws = None
        self.connected = asyncio.Event()

    async def handler(self, ws):
        self.ws = ws
        self.connected.set()
        async for raw in ws:
            msg = json.loads(raw)
            if msg["t"] == "ping":
                continue
            await self.inbox.put(msg)

    async def next(self, t: str, timeout=5.0) -> dict:
        while True:
            msg = await asyncio.wait_for(self.inbox.get(), timeout)
            if msg["t"] == t:
                return msg

    async def cmd(self, **kw) -> dict:
        await self.ws.send(json.dumps({"t": "cmd", **kw}))
        while True:
            res = await self.next("result")
            if res["id"] == kw["id"]:
                return res


@pytest.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setattr("deskswitch_agent.core.INPUT_VERIFY_INTERVAL", 0.01)
    monkeypatch.setattr("deskswitch_agent.core.INPUT_RETRY_TIMEOUT", 0.0)
    panel = Panel()
    server = await websockets.serve(panel.handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    cfg = Config(server=f"ws://127.0.0.1:{port}/ws", poll_interval=0.1, ping_interval=0.2)
    plat = FakePlatform()
    agent = Agent(cfg, plat, state_dir=tmp_path)
    task = asyncio.create_task(agent.run())
    await asyncio.wait_for(panel.connected.wait(), 5)
    yield panel, agent, plat
    agent.stop()
    task.cancel()
    server.close()


async def test_hello_and_status(env):
    panel, agent, _ = env
    hello = await panel.next("hello")
    assert hello["proto"] == 1 and hello["os"] == "windows" and hello["agentId"]
    st = await panel.next("status")
    assert {d["serial"] for d in st["displays"]} == {"S7LMQS054402", "22210B010697"}
    assert st["displays"][0]["input"] == 15
    assert st["usb"] == {"kvmHere": True, "devices": ["Wooting"]}


async def test_set_input_waits_for_slow_monitor(env):
    panel, _, plat = env
    await panel.next("status")
    res = await panel.cmd(id=7, op="set_input", serial="S7LMQS054402", value=26)
    assert res == {"t": "result", "id": 7, "ok": True}
    assert plat.displays["S7LMQS054402"].input == 26


async def test_errors(env):
    panel, _, _ = env
    await panel.next("status")
    assert (await panel.cmd(id=1, op="nope"))["error"] == "unknown_op"
    assert (await panel.cmd(id=2, op="set_input", serial="X", value=1))["error"] == "display_not_found"
    assert (await panel.cmd(id=3, op="set_input"))["error"] == "bad_request"
    assert (await panel.cmd(id=4, op="display_disable", serial="S7LMQS054402"))["ok"]
    assert (await panel.cmd(id=5, op="display_disable", serial="22210B010697"))["error"] == "last_display"


async def test_status_pushed_on_change(env):
    panel, _, plat = env
    await panel.next("status")
    plat.vids = set()  # KVM switched away
    st = await panel.next("status")
    assert st["usb"]["kvmHere"] is False


async def test_hotkey_event(env):
    panel, _, plat = env
    await panel.next("status")
    plat.on_action("preset:split_a")
    ev = await panel.next("event")
    assert ev == {"t": "event", "name": "hotkey", "action": "preset", "preset": "split_a"}


async def test_reconnects(env):
    panel, _, _ = env
    await panel.next("hello")
    panel.connected.clear()
    await panel.ws.close()
    await asyncio.wait_for(panel.connected.wait(), 5)
    assert (await panel.next("hello"))["t"] == "hello"


async def test_falls_back_to_last_known_ip(tmp_path, monkeypatch):
    panel = Panel()
    server = await websockets.serve(panel.handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    (tmp_path / "panel_ip.txt").write_text("127.0.0.1")
    cfg = Config(server=f"ws://deskswitch-test.invalid:{port}/ws", poll_interval=0.1, ping_interval=0.2)
    agent = Agent(cfg, FakePlatform(), state_dir=tmp_path)
    task = asyncio.create_task(agent.run())
    try:
        await asyncio.wait_for(panel.connected.wait(), 5)
        assert (await panel.next("hello"))["t"] == "hello"
    finally:
        agent.stop()
        task.cancel()
        server.close()


def test_remembers_ip(tmp_path):
    agent = Agent(Config(server="ws://deskswitch.local/ws"), FakePlatform(), state_dir=tmp_path)

    class WS:
        remote_address = ("192.168.1.248", 80)

    agent._remember_ip(WS())
    assert agent._fallback_url() == "ws://192.168.1.248/ws"


def test_parse_edid():
    edid = bytearray(128)
    edid[0:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
    edid[8:10] = (0x06B3).to_bytes(2, "big")  # 'AUS'
    edid[54:59] = b"\x00\x00\x00\xff\x00"
    edid[59:72] = b"S7LMQS054402\n"
    edid[72:77] = b"\x00\x00\x00\xfc\x00"
    edid[77:90] = b"PG32UCDP\n    "
    info = parse_edid(bytes(edid))
    assert info["vendor"] == "AUS" and info["serial"] == "S7LMQS054402" and info["name"] == "PG32UCDP"


async def test_reconnect_request(env):
    panel, agent, _ = env
    await panel.next("hello")
    panel.connected.clear()
    agent.reconnect()
    await asyncio.wait_for(panel.connected.wait(), 3)
    assert (await panel.next("hello"))["t"] == "hello"


async def test_usb_change_pushed_without_polling(tmp_path):
    panel = Panel()
    server = await websockets.serve(panel.handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    cfg = Config(server=f"ws://127.0.0.1:{port}/ws", poll_interval=60, ping_interval=60)
    plat = FakePlatform()
    agent = Agent(cfg, plat, state_dir=tmp_path)
    task = asyncio.create_task(agent.run())
    try:
        await asyncio.wait_for(panel.connected.wait(), 5)
        assert (await panel.next("status"))["usb"]["kvmHere"] is True
        plat.vids = set()
        for _ in range(3):  # a burst of hot-plug events -> one status
            plat.on_usb()
        st = await panel.next("status", timeout=2)
        assert st["usb"] == {"kvmHere": False, "devices": []}
        with pytest.raises(asyncio.TimeoutError):
            await panel.next("status", timeout=0.8)
    finally:
        agent.stop()
        task.cancel()
        server.close()
