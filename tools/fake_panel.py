"""Stand-in for the CrowPanel WebSocket server, for testing agents without the ESP32.

    python tools/fake_panel.py [--port 8765]
    agent:  deskswitch-agent run --server ws://localhost:8765/ws

Type commands on stdin (sent to every connected agent):
    status                     get_status
    input <serial> <value>     set_input (value decimal or 0x..)
    disable <serial>           display_disable
    enable <serial>            display_enable
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import sys

import websockets

clients: set = set()
ids = itertools.count(1)


async def handler(ws):
    clients.add(ws)
    peer = ws.remote_address
    try:
        async for raw in ws:
            msg = json.loads(raw)
            t = msg.get("t")
            if t == "ping":
                await ws.send(json.dumps({"t": "pong"}))
                continue
            print(f"<- {peer}: {raw}", flush=True)
            if t == "hello":
                role = "pc" if msg.get("os") == "windows" else "mac"
                await ws.send(json.dumps({"t": "welcome", "proto": 1, "role": role, "config": {}}))
    finally:
        clients.discard(ws)
        print(f"-- {peer} disconnected", flush=True)


def parse(line: str) -> dict | None:
    p = line.split()
    if not p:
        return None
    cid = next(ids)
    if p[0] == "status":
        return {"t": "cmd", "id": cid, "op": "get_status"}
    if p[0] == "input" and len(p) == 3:
        return {"t": "cmd", "id": cid, "op": "set_input", "serial": p[1], "value": int(p[2], 0)}
    if p[0] in ("disable", "enable") and len(p) == 2:
        return {"t": "cmd", "id": cid, "op": f"display_{p[0]}", "serial": p[1]}
    print("? status | input <serial> <value> | disable <serial> | enable <serial>")
    return None


async def console():
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:  # no stdin (background run): keep serving
            await asyncio.Event().wait()
        msg = parse(line)
        if msg:
            print(f"-> {json.dumps(msg)}", flush=True)
            for c in list(clients):
                await c.send(json.dumps(msg))


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    async with websockets.serve(handler, "0.0.0.0", args.port):
        print(f"fake panel on ws://localhost:{args.port}/ws", flush=True)
        await console()


if __name__ == "__main__":
    asyncio.run(main())
