# Network Mode Events

| Event type | Fields | Notes |
|---|---|---|
| `network_mode_state` | `mode`, `ip`, `ssid`, `connected` | Emitted on Remote Mode AP start, Client Mode STA connect/disconnect, and stop. |
| `network_mode_error` | `mode`, `error` | Emitted when a persisted boot mode fails to restore. |
| `network_diag` | `stage`, `result`, optional `error`, `wifi_mode`, `channel`, `count`, `heap`, `uptime` | Bounded Wi-Fi/network-mode diagnostic event for start, stop, radio recovery, and scan failures/results. Never includes credentials or API keys. |

The HTTP API does not emit or expose captured credentials, portal form data, or
PCAP contents.

The Android app forwards `network_diag` events to Logcat under
`NRSuiteFirmwareDiag` and to the app runtime log.
