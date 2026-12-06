"""Write-only native credentials behind a peer-checked, standalone-only socket.
Metadata snapshots bind each replacement to its exact TLS/authentication endpoint.
There is deliberately no credential-read operation.
"""

import fcntl
import json
import logging
import os
from pathlib import Path
import re
import socket
import struct
import threading
import time
import uuid

from pydantic import Field, SecretStr
import yaml
from .config import Model, Profile
from .bindings import Account, resolve_account, profile_digest
from .store import atomic_write

log = logging.getLogger(__name__)

MAX_REQUEST = 131072
METADATA_FIELDS = set(Profile.model_fields) - {"secret_file", "binding_version"}
CONNECTION_FIELDS = (
    "kind",
    "server",
    "port",
    "security",
    "username",
    "tenant_id",
    "client_id",
    "certificate_thumbprint",
)


class AccountUpdate(Model):
    job: str = Field(pattern=r"^set-account$")
    profile: dict
    previous: Profile | None = None
    networks: list[str] = Field(min_length=1, max_length=32)
    senders: list[str] = Field(min_length=1, max_length=1000)
    recipients: list[str] = Field(default_factory=list, max_length=1000)
    secret: SecretStr | None = None


class Rejected(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def validate_secret(profile, value):
    if not value or len(value.encode()) > 65536 or "\x00" in value:
        raise Rejected("credential_invalid")
    if profile.kind == "google":
        try:
            data = json.loads(value)
        except ValueError:
            raise Rejected("credential_invalid") from None
        if not isinstance(data, dict) or not all(
            isinstance(data.get(k), str) and data[k]
            for k in ("client_id", "client_secret", "refresh_token")
        ):
            raise Rejected("credential_invalid")
        if (
            data.get("type", "authorized_user") != "authorized_user"
            or data.get("token_uri", "https://oauth2.googleapis.com/token")
            != "https://oauth2.googleapis.com/token"
        ):
            raise Rejected("credential_invalid")
    elif profile.certificate_thumbprint:
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

        try:
            key = load_pem_private_key(value.encode(), password=None)
        except (TypeError, ValueError):
            raise Rejected("credential_invalid") from None
        if not isinstance(key, RSAPrivateKey) or key.key_size < 2048:
            raise Rejected("credential_invalid")
    elif "\n" in value or "\r" in value:
        raise Rejected("credential_invalid")


def set_account(
    request,
    policy=Path("/policy"),
    secrets=Path("/run/secrets"),
    management="standalone",
):
    if management != "standalone":
        raise Rejected("read_only")
    body = AccountUpdate.model_validate(request)
    if not set(body.profile) <= METADATA_FIELDS or "id" not in body.profile:
        raise Rejected("validation_failed")
    supplied = body.secret is not None and bool(body.secret.get_secret_value())
    # Validate metadata without letting a caller select a credential filename.
    auth_needed = body.profile.get("kind", "m365") != "smtp" or bool(
        body.profile.get("username")
    )
    candidate = Profile.model_validate(
        {**body.profile, "secret_file": "/run/secrets/pending" if auth_needed else ""}
    )
    policy = Path(policy)
    secrets = Path(secrets)
    # Separate OS identity owns these two narrow writable directories.
    with (policy / "provision.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        previous = body.previous
        if previous:
            if previous.id != candidate.id:
                raise Rejected("validation_failed")
            resolve_account(previous, policy / "accounts.yml")
        changed = not previous or any(
            getattr(candidate, k) != getattr(previous, k) for k in CONNECTION_FIELDS
        )
        if auth_needed and not supplied and (changed or not previous.secret_file):
            raise Rejected("credential_required")
        if supplied and not auth_needed:
            raise Rejected("credential_invalid")
        candidate.binding_version = uuid.uuid4().hex
        filename = ""
        if supplied:
            validate_secret(candidate, body.secret.get_secret_value())
            filename = f"gui_{candidate.id}_{uuid.uuid4().hex}"
            candidate.secret_file = "/run/secrets/" + filename
        else:
            candidate.secret_file = (
                previous.secret_file if auth_needed and previous else ""
            )
        account = Account(
            profile=candidate,
            networks=body.networks,
            senders=body.senders,
            recipients=body.recipients,
        )
        folder = policy / "account-versions" / candidate.id
        if folder.is_symlink() or folder.parent.is_symlink():
            raise Rejected("storage_unavailable")
        folder.mkdir(parents=True, exist_ok=True, mode=0o750)
        target = folder / (profile_digest(candidate) + ".yml")
        # One metadata version is immutable. It cannot be reused to widen its policy.
        metadata = yaml.safe_dump(account.model_dump(), sort_keys=False)
        if len(metadata.encode()) > 131072:
            raise Rejected("payload_too_large")
        if target.exists():
            if target.read_text() != metadata:
                raise Rejected("credential_policy_conflict")
        else:
            if supplied:
                directory = os.open(
                    secrets, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                )
                try:
                    fd = os.open(
                        filename,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        0o600,
                        dir_fd=directory,
                    )
                    with os.fdopen(fd, "w") as stream:
                        stream.write(body.secret.get_secret_value())
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.fsync(directory)
                finally:
                    os.close(directory)
            atomic_write(target, metadata)
        if previous:
            pending = policy / "pending-replacements"
            pending.mkdir(exist_ok=True, mode=0o750)
            atomic_write(
                pending / (profile_digest(candidate) + ".json"),
                json.dumps(
                    {"previous": previous.model_dump(), "new": candidate.model_dump()}
                ),
            )
        return {
            "ok": True,
            "account": account.model_dump(),
            "credential_configured": bool(candidate.secret_file),
        }


def retire_replaced(config, policy=Path("/policy"), secrets=Path("/run/secrets")):
    """After activation, retire old metadata and remove only service-generated files.
    External Docker/native secrets stay operator-owned; their old binding is retired.
    """
    policy = Path(policy)
    secrets = Path(secrets)
    active = {p.id: p for p in config.profiles}
    active_files = {p.secret_file for p in config.profiles}
    pending = policy / "pending-replacements"
    if not pending.exists():
        return
    retired = policy / "retired-accounts"
    retired.mkdir(exist_ok=True, mode=0o750)
    with (policy / "provision.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for record in pending.glob("*.json"):
            if (
                record.is_symlink()
                or not re.fullmatch("[0-9a-f]{64}.json", record.name)
                or record.stat().st_size > 16384
            ):
                continue
            data = json.loads(record.read_text())
            previous = Profile.model_validate(data["previous"])
            new = Profile.model_validate(data["new"])
            if previous.id != new.id:
                raise ValueError("Invalid replacement record")
            if (
                active.get(new.id) != new
                and not (retired / (profile_digest(new) + ".txt")).exists()
            ):
                continue
            atomic_write(retired / (profile_digest(previous) + ".txt"), "retired\n")
            filename = Path(previous.secret_file).name
            if (
                previous.secret_file not in active_files
                and previous.binding_version
                and re.fullmatch(
                    "gui_" + re.escape(previous.id) + "_[0-9a-f]{32}", filename
                )
            ):
                dead_credentials = policy / "retired-credentials"
                dead_credentials.mkdir(exist_ok=True, mode=0o750)
                atomic_write(dead_credentials / filename, "retired\n")
                (secrets / filename).unlink(missing_ok=True)
                directory = os.open(
                    secrets, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                )
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            record.unlink()


def retirement_loop():
    from .config import parse

    while True:
        try:
            with Path("/runtime/activation.lock").open("rb") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                retire_replaced(parse(Path("/runtime/active.yml").read_text()))
        except Exception:
            log.debug("Could not check for replaced credentials to retire")
        time.sleep(2)


def dispatch(request):
    if not isinstance(request, dict):
        raise Rejected("validation_failed")
    if request.get("job") == "account-metadata":
        if set(request) != {"job", "profile"}:
            raise Rejected("validation_failed")
        profile = Profile.model_validate(request["profile"])
        account = resolve_account(profile)
        return {
            "ok": True,
            "account": account.model_dump(),
            "credential_configured": bool(profile.secret_file),
        }
    return set_account(request)


def client(request):
    encoded = json.dumps(request).encode()
    if len(encoded) > MAX_REQUEST:
        raise Rejected("payload_too_large")
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(10)
        channel.connect("/account-ipc/accounts.sock")
        channel.sendall(encoded)
        channel.shutdown(socket.SHUT_WR)
        raw = bytearray()
        while len(raw) <= MAX_REQUEST:
            part = channel.recv(min(8192, MAX_REQUEST + 1 - len(raw)))
            if not part:
                break
            raw.extend(part)
        if len(raw) > MAX_REQUEST:
            raise Rejected("storage_unavailable")
        result = json.loads(raw)
        if not result.get("ok"):
            raise Rejected(result.get("error_code", "storage_unavailable"))
        return result


def main():
    os.umask(0o027)
    management = os.environ.get("MANAGEMENT_MODE", "standalone")
    if (
        management != "standalone"
        or os.environ.get("WEB_READ_ONLY", "false").lower() != "false"
    ):
        raise SystemExit("Credential editing disabled for operator-managed mode")
    threading.Thread(target=retirement_loop, daemon=True).start()
    path = Path("/account-ipc/accounts.sock")
    path.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        os.chmod(path, 0o660)
        server.listen(8)
        while True:
            connection, _ = server.accept()
            with connection:
                connection.settimeout(5)
                result = {"ok": False, "error_code": "validation_failed"}
                try:
                    _, uid, _ = struct.unpack(
                        "3i",
                        connection.getsockopt(
                            socket.SOL_SOCKET, socket.SO_PEERCRED, 12
                        ),
                    )
                    if uid != 11001:
                        raise Rejected("read_only")
                    raw = bytearray()
                    while len(raw) <= MAX_REQUEST:
                        part = connection.recv(min(8192, MAX_REQUEST + 1 - len(raw)))
                        if not part:
                            break
                        raw.extend(part)
                    if len(raw) > MAX_REQUEST:
                        raise Rejected("payload_too_large")
                    request = json.loads(raw)
                    result = dispatch(request)
                    if request.get("job") == "set-account":
                        print(
                            json.dumps(
                                {
                                    "event": "account.provisioned",
                                    "id": result["account"]["profile"]["id"],
                                    "peer_uid": uid,
                                }
                            ),
                            flush=True,
                        )
                except Rejected as exc:
                    result = {"ok": False, "error_code": exc.code}
                except Exception:
                    # Never print a request, Pydantic input or native credential content.
                    result = {"ok": False, "error_code": "validation_failed"}
                try:
                    connection.sendall(json.dumps(result).encode())
                except OSError:
                    pass


if __name__ == "__main__":
    main()
