#!/usr/bin/env python3
"""Seal reviewed public Git blobs; never include working-directory runtime data."""

import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys

MANIFEST = "SHA256SUMS.json"
KEEPALIVED_SOURCES = {
    "examples/keepalived.conf",
    "ansible/roles/mailrelay_server/templates/keepalived.conf.j2",
}


def git(*args):
    return subprocess.check_output(["git", *args])


def entries(ref):
    command = (
        ("ls-files", "--stage", "-z")
        if ref == ":index"
        else (
            "ls-tree",
            "-rz",
            git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
            .decode()
            .strip(),
        )
    )
    tree = {}
    for record in git(*command).split(b"\0"):
        if not record:
            continue
        attrs, raw_path = record.split(b"\t", 1)
        mode, middle, last = attrs.decode().split()
        path = raw_path.decode()
        if (
            mode not in ("100644", "100755")
            or ref == ":index"
            and last != "0"
            or ref != ":index"
            and middle != "blob"
        ):
            raise ValueError("Non-file or unresolved package entry")
        tree[path] = (mode, middle if ref == ":index" else last)
    if "PUBLIC_FILES.txt" not in tree:
        raise ValueError("Public allowlist missing")
    public = git("cat-file", "blob", tree["PUBLIC_FILES.txt"][1]).decode().splitlines()
    if len(public) != len(set(public)) or set(tree) - {MANIFEST} != set(public):
        raise ValueError("Index differs from the reviewed public allowlist")
    for path in public:
        parts = tuple(part.casefold() for part in PurePosixPath(path).parts)
        if (
            not parts
            or PurePosixPath(path).is_absolute()
            or ".." in parts
            or any(
                part
                in (
                    "secrets",
                    "data",
                    "runtime",
                    "ipc",
                    "account-ipc",
                    "policy",
                    "status",
                    "managed",
                    "activation",
                    "compose.images.yml",
                    "pilot-state",
                    "arbeitsstand.md",
                    ".env",
                    ".plan-key",
                )
                or part.startswith("keepalived.conf")
                and path not in KEEPALIVED_SOURCES
                for part in parts
            )
        ):
            raise ValueError("Private path in package")
    return tree


def sealed(tree):
    return {
        "schema": 1,
        "profile": "MailRelay",
        "files": {
            path: {
                "mode": "0755" if mode == "100755" else "0644",
                "sha256": hashlib.sha256(git("cat-file", "blob", oid)).hexdigest(),
            }
            for path, (mode, oid) in sorted(tree.items())
            if path != MANIFEST
        },
    }


def main():
    if len(sys.argv) not in (2, 3) or sys.argv[1] not in ("write", "verify"):
        raise ValueError("Use write or verify [ref]")
    action = sys.argv[1]
    ref = (
        sys.argv[2] if len(sys.argv) == 3 else ":index" if action == "write" else "HEAD"
    )
    if action == "write" and ref != ":index":
        raise ValueError("Only write the index manifest")
    tree = entries(ref)
    data = sealed(tree)
    if action == "write":
        path = Path(MANIFEST)
        if path.is_symlink():
            raise ValueError("Manifest symlink rejected")
        path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
        path.chmod(0o644)
        git("add", "--", MANIFEST)
    elif (
        MANIFEST not in tree
        or json.loads(git("cat-file", "blob", tree[MANIFEST][1])) != data
    ):
        raise ValueError("Manifest mismatch")
    print(
        "MailRelay integrity OK ("
        + ref
        + ", "
        + str(len(data["files"]))
        + " public files)"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit(
            "Public package integrity check failed; review allowlist and manifest"
        ) from None
