"""Send signed GPS fixes the way a bus tracker must, to test a device registered on the GPS page.

    python scripts/gps_device_simulator.py --url https://suway-live.vercel.app \
        --device BUS-TRACKER-01 --secret <the secret shown once on the GPS page> \
        --from 30.1210,31.6350 --to 30.0444,31.2357 --every 5

Each request is a POST to /api/v1/gps/ingest with a JSON body {lat, lng, heading, speed_kmh}
and four headers: X-Device-Id, X-Timestamp (Unix seconds, within 60 s of the server clock),
X-Nonce (16-128 url-safe characters, never reused) and X-Signature: base64url (no padding) of
HMAC-SHA256(secret, device_id\\nPOST\\n/api/v1/gps/ingest\\ntimestamp\\nnonce\\nsha256_hex(body)).
"""
from __future__ import annotations

import argparse
import json
import math
import secrets
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.security.gps import GPS_INGEST_PATH, sign_gps_request  # noqa: E402


def send(base: str, device: str, secret: str, lat: float, lng: float, heading: float, speed: float) -> int:
    body = json.dumps({"lat": lat, "lng": lng, "heading": heading, "speed_kmh": speed}).encode()
    ts, nonce = str(int(time.time())), secrets.token_urlsafe(18)
    sig = sign_gps_request(device_id=device, secret=secret, method="POST", path=GPS_INGEST_PATH,
                           timestamp=ts, nonce=nonce, body=body)
    req = urllib.request.Request(base.rstrip("/") + GPS_INGEST_PATH, data=body, method="POST", headers={
        "Content-Type": "application/json", "X-Device-Id": device, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": sig})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        print("  ", e.code, e.read()[:200].decode(errors="replace"))
        return e.code


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--device", required=True)
    p.add_argument("--secret", required=True)
    p.add_argument("--from", dest="start", default="30.1210,31.6350")
    p.add_argument("--to", dest="end", default="30.0444,31.2357")
    p.add_argument("--steps", type=int, default=20)
    p.add_argument("--every", type=float, default=5.0, help="seconds between fixes")
    a = p.parse_args()
    (la1, ln1), (la2, ln2) = (map(float, a.start.split(",")), map(float, a.end.split(",")))
    heading = (math.degrees(math.atan2(ln2 - ln1, la2 - la1)) + 360) % 360
    for i in range(a.steps + 1):
        f = i / a.steps
        lat, lng = la1 + (la2 - la1) * f, ln1 + (ln2 - ln1) * f
        print(f"{i:>3} {lat:.5f},{lng:.5f} -> {send(a.url, a.device, a.secret, lat, lng, heading, 45.0)}")
        if i < a.steps:
            time.sleep(a.every)


if __name__ == "__main__":
    main()
