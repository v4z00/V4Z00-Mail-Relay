#!/usr/bin/env python3
"""Export a reviewed private migration bundle; never modify legacy clients.

Input is resolved JSON on stdin, not a raw inventory dump. Credentials are
never printed. Run with the controller's Python (PyYAML required).
"""

import argparse
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
from datetime import datetime, timezone

import yaml


def atomic(path, data):
    path = Path(path)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def private_directory(path):
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("Destination must belong to the caller and be private")


def private_target(root, relative):
    path = root
    parts = Path(relative).parts
    for part in parts[:-1]:
        path /= part
        path.mkdir(mode=0o700, exist_ok=True)
        private_directory(path)
    target = path / parts[-1]
    try:
        info = target.lstat()
    except FileNotFoundError:
        return target
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or info.st_mode & 0o077
    ):
        raise ValueError("Destination file must belong to the caller and be private")
    return target


def configuration(source, hostname):
    if not isinstance(source, dict):
        raise ValueError("Resolved source must be an object")
    required = (
        "postfix_relay_host",
        "postfix_relay_user",
        "postfix_relay_password",
        "postfix_mail_domain",
    )
    if any(
        not isinstance(source.get(key), str)
        or not source[key]
        or "{{" in source[key]
        or "\n" in source[key]
        or "\r" in source[key]
        for key in required
    ):
        raise ValueError("Missing or unresolved legacy Postfix settings")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]+", source["postfix_relay_host"]):
        raise ValueError("Legacy relay host must be a bare hostname or IPv4 address")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]+", hostname):
        raise ValueError("New relay hostname is invalid")
    port = int(source.get("postfix_relay_port", 587))
    if not 1 <= port <= 65535:
        raise ValueError("Invalid legacy relay port")
    aliases = source.get("postfix_sender_aliases", {})
    if not isinstance(aliases, dict):
        raise ValueError("Legacy sender aliases must be a mapping")
    hosts, used, ips = [], set(), set()
    for host in source.get("hosts", []):
        if not isinstance(host, dict) or not isinstance(host.get("name"), str):
            raise ValueError("Invalid selected host")
        try:
            ip = ipaddress.ip_address(host.get("ip"))
        except (ValueError, TypeError):
            raise ValueError(
                "Every selected host requires its literal relay-visible source IP"
            ) from None
        if str(ip) in ips:
            raise ValueError(
                "Duplicate source IP: resolve NAT/host identity before migration"
            )
        ips.add(str(ip))
        name = re.sub(r"[^a-z0-9_-]", "_", host["name"].lower())
        if not name or not name[0].isalpha():
            name = "host_" + name
        name = name[:36]
        unique = name
        number = 1
        while unique in used:
            number += 1
            unique = name + str(number)
        used.add(unique)
        sender = (
            host.get("sender")
            or f"{aliases.get(host['name'], 'lxc')}@{source['postfix_mail_domain']}"
        )
        if not isinstance(sender, str) or not re.fullmatch(
            r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", sender
        ):
            raise ValueError("Invalid resolved sender address")
        hosts.append(
            {
                "id": unique,
                "name": host["name"][:80],
                "networks": [f"{ip}/{ip.max_prefixlen}"],
                "sender": sender,
                "profile": "migrated",
                "enabled": True,
            }
        )
    config = {
        "schema_version": 1,
        "hostname": hostname,
        "default_profile": "migrated",
        "profiles": [
            {
                "id": "migrated",
                "name": "Migrated SMTP account",
                "kind": "smtp",
                "server": source["postfix_relay_host"],
                "port": port,
                "security": "tls" if port == 465 else "starttls",
                "username": source["postfix_relay_user"],
                "secret_file": "/run/secrets/migrated_smtp_password",
                "tenant_id": "",
                "client_id": "",
            }
        ],
        "hosts": hosts,
    }
    password = source["postfix_relay_password"]
    if len(password.encode()) > 65536:
        raise ValueError("Legacy secret too large")
    return config, password


def migrate(source, destination, hostname, apply=None):
    destination = Path(destination)
    if not destination.is_absolute() or ".." in destination.parts:
        raise ValueError("Use an absolute private destination without parent traversal")
    if any(path.is_symlink() for path in [destination, *destination.parents]):
        raise ValueError("Symlink destinations are not accepted")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_directory(destination)
    config, password = configuration(source, hostname)
    key_file = private_target(destination, ".plan-key")
    if not key_file.exists():
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(secrets.token_bytes(32))
    if key_file.stat().st_size != 32:
        raise ValueError("Invalid plan key")
    fingerprint = hmac.new(
        key_file.read_bytes(),
        json.dumps({"config": config, "password": password}, sort_keys=True).encode(),
        hashlib.sha256,
    ).hexdigest()
    plan = {
        "plan_sha256": fingerprint,
        "host_count": len(config["hosts"]),
        "account_count": 1,
        "credential_present": True,
        "configuration_owner": "standalone",
        "legacy_clients_changed": False,
        "files": [
            "mailrelay.yml",
            "relay.yml",
            "hosts.yml",
            "profiles/migrated.yml",
            "secrets/migrated_smtp_password",
            "client-vars.yml",
        ],
        "notes": [
            "New transport verifies TLS certificates; check the legacy provider first.",
            "Verify relay-visible source IPs; inventory IPs may differ behind NAT.",
            "No old SMTP credentials are removed or rotated by this export.",
        ],
    }
    atomic(
        private_target(destination, "PLAN.json"),
        (json.dumps(plan, indent=2) + "\n").encode(),
    )
    if apply is None:
        return {**plan, "state": "planned"}
    if not hmac.compare_digest(apply, fingerprint):
        raise ValueError("Plan hash changed; review a new preview")
    files = {
        "mailrelay.yml": yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
        "relay.yml": yaml.safe_dump(
            {
                key: config[key]
                for key in ("schema_version", "hostname", "default_profile")
            },
            sort_keys=False,
        ),
        "hosts.yml": yaml.safe_dump(
            config["hosts"], sort_keys=False, allow_unicode=True
        ),
        "profiles/migrated.yml": yaml.safe_dump(config["profiles"][0], sort_keys=False),
        "secrets/migrated_smtp_password": password,
        "client-vars.yml": yaml.safe_dump(
            {"mailrelay_client_host": hostname, "mailrelay_client_port": 587},
            sort_keys=False,
        ),
    }
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    targets = {relative: private_target(destination, relative) for relative in files}
    backups = {
        relative: private_target(destination, f"backups/{stamp}/{relative}")
        for relative, target in targets.items()
        if target.is_file()
    }
    for relative, text in files.items():
        target = targets[relative]
        if relative in backups:
            atomic(backups[relative], target.read_bytes())
        atomic(target, text.encode())
    return {**plan, "state": "exported", "backup_id": stamp}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-stdin", action="store_true", required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--relay-hostname", required=True)
    parser.add_argument("--apply", metavar="PLAN_SHA256")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(1048577)
        if len(raw) > 1048576:
            raise ValueError("Source JSON too large")
        result = migrate(
            json.loads(raw), args.destination, args.relay_hostname, args.apply
        )
    except (ValueError, TypeError, KeyError, OSError):
        print(
            "Migration rejected. Check resolved settings, private destination and reviewed plan hash. No legacy client was changed.",
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
