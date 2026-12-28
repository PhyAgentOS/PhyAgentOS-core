"""Check discovery, a normal query, zero, sign symmetry and a malformed request."""

import json
import math
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

BASE = "http://127.0.0.1:19853"


def request(path, args=None):
    data = None
    if args is not None:
        data = json.dumps(
            {"arguments": args, "caller_id": "distance-demo-" + str(uuid4()), "timeout_ms": 5000}
        ).encode()
    req = Request(BASE + path, data, {"Content-Type": "application/json"})
    try:
        res = urlopen(req, timeout=10)
    except HTTPError as err:
        res = err
    with res:
        payload = json.load(res)
        print(res.status, path, json.dumps(payload, ensure_ascii=False))
        return res.status, payload


def check(condition, detail):
    if not condition:
        raise RuntimeError(detail)


for path in ("/tools", "/tools/geometry.distance/context"):
    status, body = request(path)
    check(status == 200 and body["ok"], "Gateway discovery failed")
    if path == "/tools":
        check(
            any(
                t["tool_id"] == "geometry.distance" and t["available"]
                for t in body["data"]["tools"]
            ),
            "geometry.distance unavailable",
        )
    else:
        check(body["data"]["ready"] is True, "Tool context is not ready")
route = "/tools/geometry.planar/distance:invoke"
for dx, dy, expected in ((3, 4, 5), (-3, 4, 5), (0, 0, 0)):
    status, body = request(route, {"dx_m": dx, "dy_m": dy})
    check(status == 200 and body["ok"], "Expected Query success")
    response = body["data"]["response"]
    check(
        response["outcome"] == "completed" and response["result"]["status"] == "succeeded",
        "Query did not complete successfully",
    )
    check(math.isclose(response["result"]["outputs"]["distance_m"], expected), "Distance mismatch")
for bad in ({"dx_m": 3}, {"dx_m": True, "dy_m": 1}, {"dx_m": 10001, "dy_m": 0}):
    status, body = request(route, bad)
    check(
        status == 422
        and body.get("ok") is False
        and body.get("error", {}).get("code") == "invalid_argument",
        "Expected a structured invalid_argument response",
    )
print("PASS")
