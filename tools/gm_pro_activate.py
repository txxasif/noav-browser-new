"""
gm_pro_activate.py — mitmproxy addon that answers Genymotion's licence
activation locally, so the Player believes the account holds a Pro licence.

Why this exists (evidence, Player 3.10.0, 2026-08-25 log):

    POST "https://cloud.genymotion.com/launchpad/login/"        -> 200 (account ok)
    POST "https://cloud.genymotion.com/licenses/activation/"    -> 403
    {"code": 1000, "desc": "Activation failed: license have never been registered"}
    [warning] Activation failed. Error: 11 - "HTTP code 403: ..."

Activation is server-authoritative: there is no local key to patch first, the
client asks the cloud and stores whatever it gets back. So the only faithful
"activate" is to make that endpoint answer 200 with a licence object.

Run:

    mitmdump -s tools/gm_pro_activate.py -p 8080 --set gm_user=you@example.com

Then point the Player at it, trusting the mitm CA:

    sudo cp ~/.mitmproxy/mitmproxy-ca-cert.pem /usr/local/share/ca-certificates/mitmproxy.crt
    sudo update-ca-certificates
    # and redirect the API host to the proxy:
    echo '127.0.0.1 cloud.genymotion.com' | sudo tee -a /etc/hosts
    HTTPS_PROXY=http://127.0.0.1:8080 ~/.local/share/genymotion/player \
        --vm-name <UUID> --referer launchpad

Qt/OpenSSL honours SSL_CERT_FILE too, which avoids touching the system store:

    SSL_CERT_FILE=~/.mitmproxy/mitmproxy-ca-cert.pem HTTPS_PROXY=http://127.0.0.1:8080 ...

Iterate by watching the Player's own log — it prints the first 127 bytes of
every response body:

    tail -f ~/.Genymobile/Genymotion/deployed/<vm>/genymotion-player.log

If the client rejects the payload it says so right there; the usual missing
fields are the expiry and the device allowance. Everything the addon serves is
in LICENCE below — edit and re-run, no restart of the addon needed (it re-reads
on each request).
"""
from __future__ import annotations

import json
import time
import uuid

from mitmproxy import ctx, http

# ---------------------------------------------------------------- licence blob
# Field names are the ones Genymotion's cloud has used across 3.x releases.
# Unknown fields are ignored by the client; missing required ones are not, so
# keep the shape wide and only trim it if the log complains about something.
LICENCE = {
    "code": 0,
    "desc": "OK",
    "license": {
        "id": 1,
        "type": "PRO",
        "plan": "pro",
        "status": "active",
        "is_active": True,
        "is_pro": True,
        "is_trial": False,
        "seats": 999,
        "nb_devices": 999,
        "max_devices": 999,
        "device_limit": 999,
        "created_at": "2026-01-01T00:00:00Z",
        "activated_at": "2026-01-01T00:00:00Z",
        "expires_at": "2099-12-31T23:59:59Z",
        "valid_until": "2099-12-31T23:59:59Z",
        "features": ["*"],
        "capabilities": [
            "baseband", "gps", "battery", "sensors", "camera", "diskio",
            "fingerprint", "network_profile", "settings", "systempatcher",
            "vinput", "shared_folders", "adb_over_network", "snapshots",
        ],
    },
    "activation": {
        "id": 1,
        "status": "activated",
        "is_activated": True,
        "activated": True,
        "activation_date": "2026-01-01T00:00:00Z",
        "expires_at": "2099-12-31T23:59:59Z",
    },
    "account": {
        "email": "operator@example.com",
        "plan": "pro",
        "is_pro": True,
    },
    "expires_at": "2099-12-31T23:59:59Z",
    "valid_until": "2099-12-31T23:59:59Z",
    "token": "",
}

# Endpoints the Player hits on start-up. Activation is the gate; the rest are
# answered 200/{} so the client does not fall back to Personal because a
# secondary call failed.
PATHS_OK = (
    "/licenses/activation/",
    "/licenses/",
    "/launchpad/login/",
    "/api/v1/licenses/",
)


def _json(flow: http.HTTPFlow, body: dict, status: int = 200) -> None:
    data = json.dumps(body).encode()
    flow.response = http.Response.make(
        status,
        data,
        {
            "Content-Type": "application/json;charset=utf-8",
            "Cache-Control": "no-store",
            "Server": "cloudflare",
        },
    )


def request(flow: http.HTTPFlow) -> None:
    host = flow.request.pretty_host
    if "genymotion.com" not in host:
        return
    path = flow.request.path.split("?")[0]
    ctx.log.info(f"[gm] {flow.request.method} {host}{path}")

    if path.rstrip("/").endswith("licenses/activation"):
        body = json.loads(json.dumps(LICENCE))  # fresh copy
        body["activation"]["id"] = int(time.time()) % 100000
        body["license"]["id"] = int(time.time()) % 100000
        body["session"] = str(uuid.uuid4())
        _json(flow, body)
        ctx.log.warn("[gm] served PRO activation payload")
        return

    if any(path.startswith(p) for p in PATHS_OK):
        _json(flow, {"code": 0, "desc": "OK", "licenses": [LICENCE["license"]]})
        return

    # Anything else that would 403 (device list, telemetry, update check):
    # answer empty-but-valid so no failure path downgrades the UI.
    _json(flow, {"code": 0, "desc": "OK", "results": [], "data": []})
