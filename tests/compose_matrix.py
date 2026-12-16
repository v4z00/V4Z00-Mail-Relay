"""Render every supported Compose combination without starting a container.

Usage: python3 tests/compose_matrix.py COMPOSE_COMMAND...
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

MINIMUM = (2, 24, 4)
HA = {"RELAY_NODE_IP": "192.0.2.11", "RELAY_MACVLAN_NETWORK": "example_lan"}
BASE = ["-f", "compose.yml"]
HOST = [*BASE, "-f", "compose.hostdata.yml"]
MACVLAN = ["-f", "compose.macvlan.yml"]
PUBLISHED = ["-f", "docker-compose.yml"]
PUBLISHED_HA = [*PUBLISHED, "-f", "docker-compose.ha.yml"]
BUILD = [*PUBLISHED, "-f", "docker-compose.build.yml"]
REGISTRY = "ghcr.io/v4z00/v4z00-mail-relay"
PIN = "sha-0123456789ab"
WEB = ["--profile", "web"]
STANDALONE = [*WEB, "--profile", "standalone"]
COMBINATIONS = {
    "base": (BASE, {}),
    "hostdata": (HOST, {}),
    "web": ([*HOST, *WEB], {}),
    "standalone": ([*HOST, *STANDALONE], {}),
    "ha": ([*HOST, *MACVLAN], HA),
    "ha-web": ([*HOST, *MACVLAN, *WEB], HA),
}


def call(command, arguments, values):
    environment = {
        k: v for k, v in os.environ.items() if k not in {*HA, "MAIL_RELAY_IMAGE_TAG"}
    }
    return subprocess.run(
        [*command, *arguments],
        env={**environment, **values},
        capture_output=True,
        text=True,
        check=False,
    )


def rendered_config(command, arguments, values):
    result = call(command, [*arguments, "config", "--format", "json"], values)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def check_published(command):
    for existing, published, values in (
        (HOST, PUBLISHED, {}),
        ([*HOST, *STANDALONE], [*PUBLISHED, *STANDALONE], {}),
        ([*HOST, *MACVLAN, *WEB], [*PUBLISHED_HA, *WEB], HA),
    ):
        legacy = rendered_config(command, existing, values)
        package = rendered_config(
            command, published, {**values, "MAIL_RELAY_IMAGE_TAG": PIN}
        )
        # Extension fields are source YAML anchors, not part of the service model.
        legacy.pop("x-worker", None)
        package.pop("x-worker", None)
        assert package["services"].keys() == legacy["services"].keys()
        for service, data in package["services"].items():
            prefix = f"{service}-" if service in {"web", "queue", "keepalived"} else ""
            assert data.pop("image") == f"{REGISTRY}:{prefix}{PIN}"
            expected = legacy["services"][service]
            expected.pop("image")
            expected.pop("build")
        # Includes project/volume name, binds, profiles, topology and health checks.
        assert package == legacy
    fallback = rendered_config(
        command, [*BUILD, *STANDALONE], {"MAIL_RELAY_IMAGE_TAG": PIN}
    )
    for service, data in fallback["services"].items():
        target = service if service in {"web", "queue"} else "worker"
        assert data["image"] == f"v4z00-mailrelay-{target}:{PIN}"
        assert data["build"]["target"] == target
    print("PASS GHCR pin, local build and preserved legacy/HA topology")


def main(command):
    version = call(command, ["version", "--short"], {}).stdout.strip().lstrip("v")
    numbers = tuple(int(part) for part in version.split("-")[0].split(".")[:3])
    assert numbers >= MINIMUM, f"Compose {version} lacks !reset support"
    for name, (arguments, values) in COMBINATIONS.items():
        quiet = call(command, [*arguments, "config", "--quiet"], values)
        assert quiet.returncode == 0, f"{name}: {quiet.stderr}"
        rendered = call(command, [*arguments, "config", "--format", "json"], values)
        services = json.loads(rendered.stdout)["services"]
        for service, data in services.items():
            assert data["security_opt"] == ["no-new-privileges:true"], (name, service)
        assert bool(services["relay"].get("ports")) == (not values), name
        assert ("web" in services) == ("web" in arguments), name
        assert ("provisioner" in services) == ("standalone" in arguments), name
        assert ("keepalived" in services) == bool(values), name
        print(f"PASS {name}: {', '.join(sorted(services))}")
    check_published(command)
    for missing in HA:
        values = {key: value for key, value in HA.items() if key != missing}
        result = call(command, [*HOST, *MACVLAN, "config", "--quiet"], values)
        assert result.returncode and missing in result.stderr, missing
        print(f"PASS missing {missing} is rejected")
    with tempfile.TemporaryDirectory() as temporary:
        duplicate = Path(temporary) / "compose.yml"
        duplicate.write_text("services:\n  a: {image: x}\n  a: {image: y}\n")
        result = call(command, ["-f", str(duplicate), "config", "--quiet"], {})
        assert result.returncode, "Duplicate key accepted"
        print("PASS duplicate key is rejected")
    print(f"Compose {version}: all combinations valid")


if __name__ == "__main__":
    main(sys.argv[1:])
