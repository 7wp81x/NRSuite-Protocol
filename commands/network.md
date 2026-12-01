# Network Mode and Remote API Commands

USB commands for the persistent management AP / station mode and the small
authenticated HTTP API. The HTTP API and the victim captive-portal surface share one
`AsyncWebServer` listener on port `80`; they are not separate servers. The API
is not a generic bridge to the USB command dispatcher.

## USB commands

| Command | Args | Response | Notes |
|---|---|---|---|
| `NETWORK_MODE_STATUS` | none | `{ok:true,device_id,network_*} ` | Read-only runtime/config snapshot. Never includes the API bearer token or password. |
| `NETWORK_MODE_START` | `{mode:"ap"|"sta",ssid,password,channel?:int,hidden?:bool}` | `{ok:true,network_*}` or `{ok:false,error}` | Applies immediately and persists the profile in NVS. Web Mode is persistent by design: start always arms boot restore, while `NETWORK_MODE_STOP` clears it. `channel` is required for AP mode and currently limited to the active regulatory 2.4 GHz range. Empty AP password means an open AP. `hidden` hides the AP SSID from normal scans only; it is not a security control. |
| `NETWORK_MODE_STOP` | none | `{ok:true,network_*}` | Stops the management AP/STA link and clears the persisted boot-mode flag. The saved profile remains available for reuse. |
| `NETWORK_API_KEY_ROTATE` | none | `{ok:true,api_key,key_id,network_*}` | USB-only. Generates a new persistent bearer token, stores only its SHA-256 hash in NVS, and returns the token exactly once. Existing API clients are invalidated. |
| `NETWORK_API_KEY_CLEAR` | none | `{ok:true,network_*}` | USB-only. Removes the persistent API-key hash. |

`NETWORK_MODE_STATUS` and all USB responses use the flat fields:

```text
device_id
network_running
network_mode              off | ap | sta
network_ssid
network_channel
network_ip
network_auto_start
network_hidden
network_sta_connected
network_api_configured
network_api_key_id
network_api_port
network_api_up
network_api_routes_ready
network_ap_dhcp_up
reset_reason
network_api_url
web_mode_active
```

The API key itself is never returned by `STATUS` or `NETWORK_MODE_STATUS`.
The app must re-pair over USB if its encrypted local copy is lost. Each device
has its own persistent key; the app stores them in a keyring keyed by
`device_id`.

`web_mode_active` is true only while the network mode is running and the API
listener is active. It does not prove that a remote client can currently reach
the device; the app still performs the authenticated status check.

## HTTP API

The shared listener is active only while **Remote Mode** (the management AP)
is active and an API key is configured. Client Mode (STA) is USB-controlled
only and returns `503 api_unavailable` from all API endpoints. `/api/...`
routes are authenticated; other paths are captive-portal routes only while a
portal session is running. Unknown `/api/` paths return JSON `404` and are
never redirected to the victim portal.

```text
GET /api/v1/identity

GET /api/v1/status
Authorization: Bearer <persistent-api-key>

POST /api/v1/network/stop
Authorization: Bearer <persistent-api-key>
```

### Portal visitor management

While the portal is running, the authenticated Remote API exposes bounded
visitor-management endpoints:

```text
GET  /api/v1/portal/status
POST /api/v1/portal/start?ssid=<ssid>&channel=<1-14>&mode=<portal|evil_twin>&bssid=<optional>&handshake_id=<optional>&idle_kick_seconds=<0|30-600>
POST /api/v1/portal/stop
GET  /api/v1/portal/visitors
POST /api/v1/portal/operator/register
POST /api/v1/portal/visitors/kick?mac=<AA:BB:CC:DD:EE:FF>
GET  /api/v1/portal/events?since=<id>&limit=<1-20>
GET  /api/v1/portal/submissions?since=<id>&limit=<1-20>
POST /api/v1/remote/capture/start?bssid=<AA:BB:CC:DD:EE:FF>&channel=<1-14>&timeout_ms=<5000-120000>&deauth=<bool>
GET  /api/v1/remote/capture/status
GET  /api/v1/remote/capture/file?offset=<n>&limit=<1-2048>
POST /api/v1/remote/capture/delete

POST /api/v1/device/reboot

POST /api/v1/portal/template/reset?size=<1-24576>
POST /api/v1/portal/template/chunk?offset=<n>&last=<bool>&data=<base64>
GET  /api/v1/portal/template/status

POST /api/v1/wifi/scan?band=2g&settle_ms=<250-5000>&dwell_ms=<200-1000>
GET  /api/v1/wifi/scan/status
GET  /api/v1/wifi/scan/results?offset=<n>&limit=<1-8>
```

`POST /api/v1/remote/capture/start` returns `202` before the management AP is
temporarily taken down. The device performs bounded deauth/capture, restores
the management AP, and exposes the result through
`/api/v1/remote/capture/status` and `/file`. Capture and Evil Twin never run
concurrently.

`POST /api/v1/portal/start` and `/stop` return `202` before changing the
SoftAP. The `mode` parameter identifies the feature that owns the session and
must be either `portal` or `evil_twin`. The phone must reconnect to the new AP
and then resume authenticated polling. The HTML template must already be
uploaded and complete on the device; if it is not, `/portal/start` returns `409
template_not_ready` and no AP is started. Remote start is only for an authorized
lab workflow; the API transport is currently plain HTTP on the portal AP.

`GET /api/v1/portal/status` reports `portal_mode` (`portal`, `evil_twin`, or
empty), `portal_session_id` (a nonzero value that changes for each started
session), `api_events_last_id`, and `api_submissions_last_id`. Clients must use
`portal_mode` as the authoritative owner of a running session so that reopening
the app cannot relabel an Evil Twin session as Captive Portal. Persist the last
processed event/submission cursors together with `portal_session_id`; when the
session id changes, reset both cursors and process the new session from the
beginning. The `api_*_last_id` values can be used as an initial high-water mark
when a client intentionally chooses not to replay an existing ring.

The remote template endpoints write only to the fixed captive-portal HTML path,
use the existing 24 KB firmware limit, and accept offset-addressed chunks up to
4096 base64 characters. Upload completion is preserved across the internal
portal start/stop runtime cycle and is cleared when a new upload starts.
Uploading a template does not enable a generic filesystem write endpoint.

The remote scan endpoints intentionally do not call the USB `radioIdle()` path.
They scan while the management AP remains active, store a bounded 2.4 GHz
snapshot (maximum 32 results), and expose it in chunks of at most eight results.
Scans are rejected while a portal/Evil Twin session is running or another scan
is in progress. AP survival during scan must still be hardware-validated.

`POST /api/v1/portal/operator/register` resolves the authenticated caller's
source IP to its SoftAP station MAC and excludes that station from visitor
counts and visitor kicks. `GET /api/v1/portal/visitors` returns the bounded
visitor list with activity and idle metadata. The kick endpoint performs one
targeted deauth for the requested visitor and never kicks the registered
operator MAC.

`GET /api/v1/portal/events` returns a bounded, authenticated ring of recent
remote portal lifecycle/diagnostic events. `GET /api/v1/portal/submissions`
uses a **separate bounded submission ring**, so captive-portal probe traffic,
viewer events, or visitor-count changes cannot evict a credential submission
before the operator reconnects. Each item includes `id`, `timestamp`, a raw
`payload_json` payload, and a `truncated` flag. Raw submitted form fields are
included under `payload_json.data` when the payload fits the 384-byte capture
limit. Both rings are retained after portal stop so the operator can reconnect
to the management AP and retrieve final session data; they reset when the next
remote portal session starts. Clients should page with the last seen event or
submission ID and should not re-fetch `since=0` on every poll. Pagination uses
exclusive `since` cursors and reports the last returned ID; a full page must not
advance past an item that was not returned.

Remote handshake capture and Evil Twin are separate phases. A capture creates
a persistent handshake artifact; an Evil Twin start may optionally reference it
with `handshake_id`. The attached handshake is read-only context for the app's
offline password verification. Evil Twin with a target BSSID runs a deauth task
only: it does not start an EAPOL/capture sniffer, and custom-resolver DNS
sniffing is disabled for that session to preserve heap. lwIP wildcard DNS still
answers DHCP-configured portal clients. This makes Evil Twin attach-only for
handshake material.

The persistent PCAP is stored on the shared storage volume at
`/portal/handshake.pcap`. It retains the first complete M1/M2 exchange for the
selected target BSSID. When available, the target beacon is written first so
the ESSID is present in the capture. The PCAP is retained after capture/portal
stop so Android can download it after reconnecting to the management AP.

`capture/status` returns the capture state, session id, target/station MACs,
SSID when parsed from the beacon, ready state, file size, frame counter,
`m1_seen`/`m2_seen`/`m3_seen`/`m4_seen` milestone flags, and error.
`capture/file` returns a bounded base64 chunk of the committed PCAP;
callers page through `offset` until `eof` is true. The file is only exposed
after a complete M1/M2 pair has been committed. After the client has saved and
validated the downloaded file, it should call `capture/delete` so the device
does not retain a stale copy that could be mistaken for a recovered capture.

`device/reboot` requests a full device restart. It returns `202` after
authentication and is rejected with `409 device_busy` while a portal, scan,
upload, or capture is active. NVS-backed Remote Mode configuration and API
pairing are preserved; clients must expect the AP/API to disconnect and verify
the device identity after reconnecting.

`/api/v1/portal/status` and the remote/legacy capture status endpoints include
bounded device telemetry: `heap`, `heap_min_free`, `heap_max_alloc`,
`heap_largest_8bit`, `uptime`, and `reset_reason`. `heap_largest_8bit` reports
the largest contiguous 8-bit-capable free block and is the preferred signal for
diagnosing fragmentation that can break DHCP or captive-portal page delivery.
Clients should display this as operational telemetry and should not poll
`/api/v1/status` separately when the existing endpoint is already being polled.

API failures remain JSON responses. The shared listener never redirects
`/api/` requests to the victim portal: missing/invalid authentication returns
`401`, unknown API paths return `404`, and unavailable portal state returns
`409`.

After a Remote portal stop, the firmware preserves the bounded event and
submission rings long enough for the client to perform its final drain poll
(approximately 8 seconds), then releases those session buffers and any storage
lease. Clients must fetch final events/submissions during that drain window;
idle screens should not continue polling after the session and transition state
are both inactive.

The unauthenticated identity endpoint is intentionally bounded. It exists so
the Android app can distinguish "no NRSuite API" from "NRSuite API found but no
stored key":

```json
{
  "ok": true,
  "api": "nrsuite",
  "api_version": 1,
  "device_id": "NR12345678",
  "web_mode_active": true
}
```

No SSID, credentials, configuration, portal data, or controls are exposed by
`/api/v1/identity`.

Authenticated status response:

```json
{
  "ok": true,
  "api_version": 1,
  "auth": "bearer",
  "device_id": "NR12345678",
  "fw": "1.0.0-rc.2.1",
  "chip": "ESP32-C3",
  "uptime": 123456,
  "heap": 98000,
  "heap_min_free": 90000,
  "heap_max_alloc": 60000,
  "heap_largest_8bit": 60000,
  "features": ["network_mode", "http_api", "http_api_status", "http_api_network_stop"],
  "network_running": true,
  "network_mode": "ap",
  "network_ssid": "NRSuite-Operator",
  "network_channel": 6,
  "network_ip": "192.168.4.1",
  "network_auto_start": true,
  "network_hidden": false,
  "network_sta_connected": false,
  "network_api_configured": true,
  "network_api_key_id": "0123456789abcdef",
  "network_api_port": 80,
  "network_api_up": true,
  "network_api_routes_ready": true,
  "network_ap_dhcp_up": true,
  "reset_reason": "poweron",
  "network_api_url": "http://192.168.4.1",
  "web_mode_active": true
}
```

Security behavior:

- Bearer-token authentication is required on every API request.
- Invalid bearer tokens return `401 unauthorized`. The API does not apply an authentication lockout, so clients may test multiple saved device keys without one device blocking later attempts.
- The API has no CORS headers and no generic command endpoint.
- Unknown API paths return JSON `404`, never an HTTP redirect to the victim portal.
- API responses are `no-store` and include `nosniff`, `DENY`, and
  `no-referrer` headers.
- The only state-changing endpoint is `POST /api/v1/network/stop`. It returns
  `202` before stopping the AP/STA and does not expose generic command access.

The API bearer token travels over the management network without transport
encryption. Use a WPA2-protected management AP for any non-lab deployment.
Client Mode never exposes the Remote API.

## Standalone diagnostics

`tools/network_mode_serial_diag.py` can start Web Mode, query status, run a
Wi-Fi scan, and print `network_diag` events over a direct USB serial connection
while the Android app is not attached:

```bash
python3 tools/network_mode_serial_diag.py --port /dev/ttyACM0 \
  --ssid NRSuite-DIAG --password admin@nrsuite --channel 6 --scan
```

## Remote capture debugging

Use the authenticated diagnostic tool while connected to the management AP:

```bash
export NRSUITE_API_TOKEN='<device-api-token>'
python3 tools/remote_portal_http_diag.py --base-url http://192.168.4.1 identity
python3 tools/remote_portal_http_diag.py capture-start \
  --bssid AA:BB:CC:DD:EE:FF --channel 6 --timeout-ms 30000 --deauth
# Reconnect to the management AP after the capture restores it.
python3 tools/remote_portal_http_diag.py capture-status
python3 tools/remote_portal_http_diag.py capture-file --output handshake.pcap
```

`capture-status` reports `handshake_ready`, `file_size`, `session_id`, and the
last error. `capture-file` validates the PCAP magic and byte count. If the app
reports a download failure but this tool succeeds, the fault is in the Android
HTTP/download path rather than the firmware file endpoint.

For reset, watchdog, heap, or AP-disappearance diagnosis, capture the raw
serial stream without the text filter:

```bash
pio device monitor --port /dev/ttyUSB0 --baud 115200 --raw > data.raw
```

Look for `HSCAP:` lifecycle lines, reset reasons, brownout/panic markers, and
free-heap values. Do not use the filtered monitor for binary boot-loop analysis.
