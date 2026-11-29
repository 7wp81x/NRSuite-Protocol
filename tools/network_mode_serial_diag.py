#!/usr/bin/env python3
"""Standalone NRSuite network-mode / Wi-Fi diagnostic over USB serial.

Authorized testing only.

This tool talks directly to the ESP32 NRSuite frame protocol so it can start
Web Mode, query status, run a Wi-Fi scan, and print all diagnostic events while
the Android app is not connected.

Example:
  python3 network_mode_serial_diag.py --port /dev/ttyACM0 \
      --ssid NRSuite-TEST --password admin@nrsuite --channel 6 --scan
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import time
from typing import Any

try:
    import serial
except ImportError:
    print("pyserial is required: pip install pyserial", file=sys.stderr)
    raise SystemExit(2)

MAGIC = b"\xAD\xDE"
TYPE_CMD = 0x01
TYPE_RESP = 0x02
TYPE_EVENT = 0x03
TYPE_PCAP = 0x04
TYPE_ACK = 0x05
TYPE_HTML = 0x06


def encode_frame(frame_type: int, frame_id: int, payload: bytes) -> bytes:
    return MAGIC + bytes([frame_type, frame_id]) + struct.pack("<I", len(payload)) + payload


def decode_frames(buffer: bytes) -> tuple[list[tuple[int, int, bytes]], bytes]:
    frames: list[tuple[int, int, bytes]] = []
    while len(buffer) >= 8:
        start = buffer.find(MAGIC)
        if start < 0:
            return frames, b""
        if start:
            buffer = buffer[start:]
        if len(buffer) < 8:
            break
        frame_type = buffer[2]
        frame_id = buffer[3]
        length = struct.unpack("<I", buffer[4:8])[0]
        if length > 1024 * 1024:
            buffer = buffer[1:]
            continue
        if len(buffer) < 8 + length:
            break
        payload = buffer[8:8 + length]
        frames.append((frame_type, frame_id, payload))
        buffer = buffer[8 + length:]
    return frames, buffer


def print_event(frame_id: int, payload: bytes) -> None:
    text = payload.decode("utf-8", errors="replace")
    try:
        event = json.loads(text)
    except json.JSONDecodeError:
        print(f"EVENT id={frame_id} raw={text}")
        return
    event_type = event.get("type", "?")
    if event_type == "network_diag":
        print(f"DIAG id={frame_id} {json.dumps(event, separators=(',', ':'))}")
    else:
        print(f"EVENT id={frame_id} type={event_type} {json.dumps(event, separators=(',', ':'))}")


def send_and_wait(ser: serial.Serial, cmd: str, args: dict[str, Any] | None,
                  frame_id: int, timeout_s: float) -> dict[str, Any] | None:
    payload = json.dumps({"cmd": cmd, "args": args or {}}, separators=(",", ":")).encode()
    ser.write(encode_frame(TYPE_CMD, frame_id, payload))
    ser.flush()
    deadline = time.monotonic() + timeout_s
    buffer = b""
    while time.monotonic() < deadline:
        chunk = ser.read(4096)
        if chunk:
            buffer += chunk
        frames, buffer = decode_frames(buffer)
        for frame_type, fid, frame_payload in frames:
            if frame_type == TYPE_EVENT:
                print_event(fid, frame_payload)
            elif frame_type == TYPE_RESP and fid == frame_id:
                text = frame_payload.decode("utf-8", errors="replace")
                print(f"RESP {cmd} {text}")
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return None
        time.sleep(0.02)
    print(f"TIMEOUT waiting for {cmd}", file=sys.stderr)
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", required=True)
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--ssid", default="NRSuite-DIAG")
    parser.add_argument("--password", default="admin@nrsuite")
    parser.add_argument("--channel", type=int, default=6)
    parser.add_argument("--hidden", action="store_true")
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--no-stop", action="store_true")
    parser.add_argument("--timeout", type=float, default=12.0)
    args = parser.parse_args()

    frame_id = 1
    with serial.Serial(args.port, args.baud, timeout=0.1) as ser:
        time.sleep(0.4)
        ser.reset_input_buffer()

        send_and_wait(ser, "PING", {}, frame_id, 3.0)
        frame_id += 1
        send_and_wait(ser, "STATUS", {}, frame_id, 5.0)
        frame_id += 1

        start = send_and_wait(
            ser,
            "NETWORK_MODE_START",
            {
                "mode": "ap",
                "ssid": args.ssid,
                "password": args.password,
                "channel": args.channel,
                "hidden": bool(args.hidden),
                "auto_start": True,
            },
            frame_id,
            args.timeout,
        )
        frame_id += 1
        if not start or not start.get("ok"):
            print("NETWORK_MODE_START failed", file=sys.stderr)
            return 1

        send_and_wait(ser, "NETWORK_MODE_STATUS", {}, frame_id, 5.0)
        frame_id += 1

        if args.scan:
            send_and_wait(
                ser,
                "SCAN_WIFI",
                {"band": "2g", "pull_results": False, "settle_ms": 900},
                frame_id,
                45.0,
            )
            frame_id += 1
            send_and_wait(ser, "NETWORK_MODE_STATUS", {}, frame_id, 5.0)
            frame_id += 1

        if not args.no_stop:
            send_and_wait(ser, "NETWORK_MODE_STOP", {}, frame_id, 15.0)
            frame_id += 1
            time.sleep(1.0)
            send_and_wait(ser, "STATUS", {}, frame_id, 5.0)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
