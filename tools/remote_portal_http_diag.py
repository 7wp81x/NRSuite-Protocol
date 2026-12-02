#!/usr/bin/env python3
"""Standalone NRSuite Remote API / portal diagnostic over HTTP.

Authorized testing only.

This tool talks to the authenticated Remote API on the shared port 80 listener.
It is intended
for diagnosing remote portal template upload, start/stop transitions, events,
and raw captive submissions without involving the Android UI.

The test machine must be connected to the device's current AP:

* Template upload/start: connect to the management AP.
* After /portal/start: reconnect to the victim AP before querying status/events.
* After /portal/stop: reconnect to the restored management AP.

Examples:
  export NRSUITE_API_TOKEN='...'
  python3 remote_portal_http_diag.py identity
  python3 remote_portal_http_diag.py template-status
  python3 remote_portal_http_diag.py upload --html portal.html
  python3 remote_portal_http_diag.py start --ssid 'Free WiFi' --channel 6
  python3 remote_portal_http_diag.py status
  python3 remote_portal_http_diag.py events --since 0 --limit 20
  python3 remote_portal_http_diag.py submissions --since 0 --limit 20
  python3 remote_portal_http_diag.py stop
  python3 remote_portal_http_diag.py capture-start --bssid AA:BB:CC:DD:EE:FF --channel 6
  python3 remote_portal_http_diag.py capture-status
  python3 remote_portal_http_diag.py capture-file --output handshake.pcap
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


DEFAULT_BASE_URL = "http://192.168.4.1"
MAX_TEMPLATE_BYTES = 24 * 1024
DEFAULT_CHUNK_SIZE = 512


class DiagError(RuntimeError):
    pass


def _json_or_text(raw: bytes) -> Any:
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def print_response(label: str, status: int | None, payload: Any) -> None:
    print(f"\n[{label}] status={status}")
    if isinstance(payload, (dict, list)):
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(payload)


def http_request(
    args: argparse.Namespace,
    method: str,
    path: str,
    query: dict[str, Any] | None = None,
    *,
    expect_json: bool = True,
    timeout: float | None = None,
) -> tuple[int | None, Any]:
    url = args.base_url.rstrip("/") + path
    if query:
        encoded = urllib.parse.urlencode(
            {key: str(value).lower() if isinstance(value, bool) else value
             for key, value in query.items() if value is not None}
        )
        if encoded:
            url += "?" + encoded

    headers = {
        "Accept": "application/json",
        "Connection": "close",
        "User-Agent": "nrsuite-remote-portal-diag/1.0",
    }
    if args.token:
        headers["Authorization"] = f"Bearer {args.token}"

    data = b"" if method.upper() == "POST" else None
    request = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    if args.verbose:
        print(f"> {method.upper()} {url}")
        if args.token:
            print("> Authorization: Bearer <redacted>")

    timeout = timeout if timeout is not None else args.timeout
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
            raw = response.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read()
    except urllib.error.URLError as exc:
        print(f"\n[{method.upper()} {path}] request failed: {exc.reason}", file=sys.stderr)
        return None, None

    payload = _json_or_text(raw) if expect_json else raw.decode("utf-8", errors="replace")
    if args.verbose or status is None or status < 200 or status >= 300:
        print_response(f"{method.upper()} {path}", status, payload)
    return status, payload


def require_token(args: argparse.Namespace) -> None:
    if not args.token:
        raise DiagError(
            "Remote API token required. Pass --token or set NRSUITE_API_TOKEN."
        )


def command_identity(args: argparse.Namespace) -> int:
    status, payload = http_request(args, "GET", "/api/v1/identity")
    print_response("identity", status, payload)
    return 0 if status == 200 else 1


def command_status(args: argparse.Namespace) -> int:
    require_token(args)
    status, payload = http_request(args, "GET", "/api/v1/portal/status")
    print_response("portal/status", status, payload)
    return 0 if status == 200 else 1


def command_device_status(args: argparse.Namespace) -> int:
    require_token(args)
    status, payload = http_request(args, "GET", "/api/v1/status")
    print_response("device/status", status, payload)
    return 0 if status == 200 else 1


def command_template_status(args: argparse.Namespace) -> int:
    require_token(args)
    status, payload = http_request(args, "GET", "/api/v1/portal/template/status")
    print_response("portal/template/status", status, payload)
    return 0 if status == 200 else 1


def command_upload(args: argparse.Namespace) -> int:
    require_token(args)
    html_path = Path(args.html)
    if not html_path.is_file():
        raise DiagError(f"HTML file not found: {html_path}")
    payload = html_path.read_bytes()
    if not payload:
        raise DiagError("HTML file is empty")
    if len(payload) > MAX_TEMPLATE_BYTES:
        raise DiagError(
            f"HTML file is {len(payload)} bytes; firmware limit is {MAX_TEMPLATE_BYTES}"
        )

    print(f"Uploading {html_path} ({len(payload)} bytes) to {args.base_url}")

    status, response = http_request(
        args,
        "POST",
        "/api/v1/portal/template/reset",
        {"size": len(payload)},
    )
    if status is None or not 200 <= status < 300:
        print("Template reset failed; stopping.", file=sys.stderr)
        return 1

    chunk_size = max(1, min(args.chunk_size, 4096))
    offset = 0
    chunk_index = 0
    while offset < len(payload):
        chunk = payload[offset:offset + chunk_size]
        last = offset + len(chunk) >= len(payload)
        encoded = base64.b64encode(chunk).decode("ascii")
        status, response = http_request(
            args,
            "POST",
            "/api/v1/portal/template/chunk",
            {
                "offset": offset,
                "last": last,
                "data": encoded,
            },
            timeout=max(args.timeout, 8.0),
        )
        if status is None or not 200 <= status < 300:
            print(
                f"Template chunk {chunk_index} at offset {offset} failed.",
                file=sys.stderr,
            )
            return 1
        offset += len(chunk)
        chunk_index += 1
        print(f"  chunk {chunk_index}: {offset}/{len(payload)} bytes", flush=True)
        if args.chunk_delay > 0:
            time.sleep(args.chunk_delay)

    status, response = http_request(args, "GET", "/api/v1/portal/template/status")
    print_response("final template status", status, response)
    if status != 200 or not isinstance(response, dict):
        return 1
    if not response.get("html_complete", False):
        print("Template did not reach html_complete=true.", file=sys.stderr)
        return 1
    print("Template upload complete.")
    return 0


def command_start(args: argparse.Namespace) -> int:
    require_token(args)
    status, template = http_request(args, "GET", "/api/v1/portal/template/status")
    print_response("pre-start template status", status, template)
    if status != 200 or not isinstance(template, dict) or not template.get("html_complete"):
        print("Refusing to start: template is not complete.", file=sys.stderr)
        return 1

    query = {
        "ssid": args.ssid,
        "channel": args.channel,
        "idle_kick_seconds": args.idle_kick_seconds,
        "show_notice": args.show_notice,
        "dns_hijack": args.dns_hijack,
    }
    if args.bssid:
        query["bssid"] = args.bssid
    status, response = http_request(args, "POST", "/api/v1/portal/start", query)
    print_response("portal/start", status, response)
    if status is None or not 200 <= status < 300:
        return 1
    print(
        "\nThe device is transitioning its SoftAP. Reconnect this machine to "
        f"'{args.ssid}', then run:\n"
        "  python3 remote_portal_http_diag.py status\n"
        "  python3 remote_portal_http_diag.py events --since 0 --limit 20\n"
        "  python3 remote_portal_http_diag.py submissions --since 0 --limit 20"
    )
    return 0


def command_stop(args: argparse.Namespace) -> int:
    require_token(args)
    status, response = http_request(args, "POST", "/api/v1/portal/stop")
    print_response("portal/stop", status, response)
    if status is None or not 200 <= status < 300:
        return 1
    print(
        "\nThe device is restoring the management AP. Reconnect this machine "
        "to the management AP, then run:\n"
        "  python3 remote_portal_http_diag.py identity\n"
        "  python3 remote_portal_http_diag.py status"
    )
    return 0


def command_capture_start(args: argparse.Namespace) -> int:
    require_token(args)
    query = {
        "bssid": args.bssid,
        "channel": args.channel,
        "timeout_ms": args.timeout_ms,
        "deauth": args.deauth,
    }
    status, response = http_request(
        args, "POST", "/api/v1/remote/capture/start", query
    )
    print_response("remote/capture/start", status, response)
    if status is None or not 200 <= status < 300:
        return 1
    print(
        "\nCapture accepted. The management AP may disappear while the bounded "
        "capture runs. Reconnect to the management AP when it returns, then run:\n"
        "  python3 remote_portal_http_diag.py capture-status\n"
        "  python3 remote_portal_http_diag.py capture-file --output handshake.pcap"
    )
    return 0


def command_capture_status(args: argparse.Namespace) -> int:
    require_token(args)
    status, response = http_request(args, "GET", "/api/v1/remote/capture/status")
    print_response("remote/capture/status", status, response)
    return 0 if status == 200 else 1


def command_capture_file(args: argparse.Namespace) -> int:
    require_token(args)
    output = Path(args.output)
    offset = 0
    total = 0
    with output.open("wb") as handle:
        while True:
            status, response = http_request(
                args,
                "GET",
                "/api/v1/remote/capture/file",
                {"offset": offset, "limit": args.chunk_size},
            )
            if status != 200 or not isinstance(response, dict):
                print(
                    f"Handshake file download failed at offset {offset}: "
                    f"status={status} response={response}",
                    file=sys.stderr,
                )
                return 1
            encoded = response.get("data", "")
            chunk = base64.b64decode(encoded) if encoded else b""
            handle.write(chunk)
            total = int(response.get("total_size", total))
            offset += len(chunk)
            if response.get("eof"):
                break
            if not chunk:
                print("Handshake file download stalled.", file=sys.stderr)
                return 1
    print(f"Wrote {output} ({offset} bytes; device reports {total}).")
    if offset <= 24:
        print("Downloaded file is too small to be a valid PCAP.", file=sys.stderr)
        return 1
    with output.open("rb") as handle:
        magic = handle.read(4)
    if magic != b"\xd4\xc3\xb2\xa1" and magic != b"\xa1\xb2\xc3\xd4":
        print(
            f"Downloaded file has unexpected PCAP magic: {magic.hex()}",
            file=sys.stderr,
        )
        return 1
    if total and offset != total:
        print(f"Size mismatch: got {offset}, expected {total}.", file=sys.stderr)
        return 1
    print("PCAP header validation passed.")
    return 0


def command_events(args: argparse.Namespace) -> int:
    require_token(args)
    status, response = http_request(
        args,
        "GET",
        "/api/v1/portal/events",
        {"since": args.since, "limit": args.limit},
    )
    print_response("portal/events", status, response)
    return 0 if status == 200 else 1


def command_submissions(args: argparse.Namespace) -> int:
    require_token(args)
    status, response = http_request(
        args,
        "GET",
        "/api/v1/portal/submissions",
        {"since": args.since, "limit": args.limit},
    )
    print_response("portal/submissions", status, response)
    return 0 if status == 200 else 1


def command_watch_events(args: argparse.Namespace) -> int:
    require_token(args)
    last_id = args.since
    print(f"Watching events from id {last_id}; press Ctrl-C to stop.")
    try:
        while True:
            status, response = http_request(
                args,
                "GET",
                "/api/v1/portal/events",
                {"since": last_id, "limit": args.limit},
            )
            if status == 200 and isinstance(response, dict):
                events = response.get("events", [])
                for event in events:
                    print(json.dumps(event, sort_keys=True))
                    last_id = max(last_id, int(event.get("id", last_id)))
            elif status is not None:
                print(f"Event poll returned HTTP {status}", file=sys.stderr)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.getenv("NRSUITE_API_URL", DEFAULT_BASE_URL))
    parser.add_argument("--token", default=os.getenv("NRSUITE_API_TOKEN", ""))
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--verbose", action="store_true")

    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("identity", help="Check the unauthenticated identity endpoint")

    subparsers.add_parser("status", help="Read authenticated portal status")
    subparsers.add_parser(
        "device-status", help="Read authenticated device status (including uptime)"
    )

    subparsers.add_parser("template-status", help="Read template upload status")

    upload = subparsers.add_parser("upload", help="Upload an HTML template")
    upload.add_argument("--html", required=True)
    upload.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE)
    upload.add_argument("--chunk-delay", type=float, default=0.05)

    start = subparsers.add_parser("start", help="Start the portal after upload")
    start.add_argument("--ssid", required=True)
    start.add_argument("--channel", type=int, default=6)
    start.add_argument("--bssid", default="")
    start.add_argument("--idle-kick-seconds", type=int, default=120)
    start.add_argument("--show-notice", action=argparse.BooleanOptionalAction, default=False)
    start.add_argument("--dns-hijack", action=argparse.BooleanOptionalAction, default=True)

    subparsers.add_parser("stop", help="Stop the portal")

    capture_start = subparsers.add_parser(
        "capture-start", help="Start a bounded remote handshake capture"
    )
    capture_start.add_argument("--bssid", required=True)
    capture_start.add_argument("--channel", type=int, default=6)
    capture_start.add_argument("--timeout-ms", type=int, default=30000)
    capture_start.add_argument("--deauth", action=argparse.BooleanOptionalAction, default=True)
    subparsers.add_parser(
        "capture-status", help="Read remote handshake capture status"
    )
    capture_file = subparsers.add_parser(
        "capture-file", help="Download the persisted ESP32 handshake PCAP"
    )
    capture_file.add_argument("--output", required=True)
    capture_file.add_argument("--chunk-size", type=int, default=2048)

    events = subparsers.add_parser("events", help="Fetch recent remote portal events")
    events.add_argument("--since", type=int, default=0)
    events.add_argument("--limit", type=int, default=20)

    submissions = subparsers.add_parser(
        "submissions", help="Fetch recent raw captive submissions"
    )
    submissions.add_argument("--since", type=int, default=0)
    submissions.add_argument("--limit", type=int, default=20)

    watch = subparsers.add_parser("watch-events", help="Poll and print events")
    watch.add_argument("--since", type=int, default=0)
    watch.add_argument("--limit", type=int, default=20)
    watch.add_argument("--interval", type=float, default=2.0)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    commands = {
        "identity": command_identity,
        "status": command_status,
        "device-status": command_device_status,
        "template-status": command_template_status,
        "upload": command_upload,
        "start": command_start,
        "stop": command_stop,
        "capture-start": command_capture_start,
        "capture-status": command_capture_status,
        "capture-file": command_capture_file,
        "events": command_events,
        "submissions": command_submissions,
        "watch-events": command_watch_events,
    }
    try:
        return commands[args.command](args)
    except DiagError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
