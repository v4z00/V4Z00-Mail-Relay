"""Run inside web: prove allowed activation and policy rejection without mail."""

import json
import os
import urllib.request
from pathlib import Path

from app.api import ADMIN_HEADER, read_admin_token

origin = os.environ["PUBLIC_ORIGIN"]
admin_token = read_admin_token().decode("ascii")


def request(path, body=None):
    req = urllib.request.Request(
        "http://127.0.0.1:8080/api/" + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Content-Type": "application/json",
            "Origin": origin,
            ADMIN_HEADER: admin_token,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as result:
            return result.status, json.load(result)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


status, config = request("config")
assert status == 200 and config["activation_available"] and not config["read_only"]
original = config["draft"]["yaml"]
_, saved = request(
    "config", {"yaml": original, "revision": config["draft"]["revision"]}
)
status, result = request("activate", {"revision": saved["revision"]})
assert status == 200 and result["ok"]
active = Path("/runtime/active.yml").read_bytes()
# A UI attacker can write drafts, but must not route credentials elsewhere.
_, validated = request("validate", {"yaml": saved["yaml"]})
malicious = validated["config"]
malicious["profiles"][0]["server"] = "credential-exfiltration.invalid"
_, bad = request("validate", {"config": malicious})
_, changed = request("config", {"yaml": bad["yaml"], "revision": saved["revision"]})
try:
    status, rejected = request("activate", {"revision": changed["revision"]})
    assert status == 503 and rejected["error_code"] == "activation_blocked"
    assert Path("/runtime/active.yml").read_bytes() == active
finally:
    status, restored = request(
        "config", {"yaml": saved["yaml"], "revision": changed["revision"]}
    )
    assert status == 200
print(
    "PASS: allowed UI activation through peer-checked broker; malicious endpoint rejected; active config unchanged; original draft restored"
)
