"""Write-only native credentials behind a peer-checked, standalone-only socket.
Metadata snapshots bind each replacement to its exact TLS/authentication endpoint.
There is deliberately no credential-read operation.
"""

import fcntl
from itertools import islice
import json
import logging
import os
from pathlib import Path
import re
import socket
import stat
import struct
import threading
import time
import uuid

from pydantic import Field, SecretStr
import yaml
from .config import Model, Profile, parse
from .bindings import (
    GENERATED_CREDENTIAL,
    Account,
    generated_credential,
    resolve_account,
    profile_digest,
)
from .broker import read_draft
from .store import atomic_write

log = logging.getLogger(__name__)

MAX_REQUEST = 131072
UNSAVED_GRACE = 24 * 60 * 60
CLEANUP_BATCH = 32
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
                claims = policy / "unactivated-credentials"
                if claims.is_symlink():
                    raise Rejected("storage_unavailable")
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
                        # Record provenance before writing any credential value.
                        atomic_write(
                            claims / filename, str(os.fstat(stream.fileno()).st_ino)
                        )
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
        if not supplied and (filename := generated_credential(candidate)):
            claim = policy / "unactivated-credentials" / filename
            if claim.is_file() and not claim.is_symlink():
                # Another account version now references it in an unsaved draft.
                os.utime(claim, None, follow_symlinks=False)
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
    with (policy / "provision.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pending = policy / "pending-replacements"
        if not pending.is_symlink():
            _retire_replaced(
                config, config.profiles, policy, secrets, pending.glob("*.json")
            )


def _retire_replaced(config, protected, policy, secrets, records):
    active = {p.id: p for p in config.profiles}
    protected_files = {p.secret_file for p in protected}
    retired = policy / "retired-accounts"
    for record in records:
        if (
            record.is_symlink()
            or not re.fullmatch(r"[0-9a-f]{64}\.json", record.name)
            or not record.is_file()
            or record.stat().st_size > 16384
        ):
            continue
        data = json.loads(record.read_text())
        previous = Profile.model_validate(data["previous"])
        new = Profile.model_validate(data["new"])
        if previous.id != new.id:
            raise ValueError("Invalid replacement record")
        if previous in protected or (
            active.get(new.id) != new
            and not (retired / (profile_digest(new) + ".txt")).exists()
        ):
            continue
        atomic_write(retired / (profile_digest(previous) + ".txt"), "retired\n")
        filename = generated_credential(previous)
        if filename and previous.secret_file not in protected_files:
            directory = os.open(secrets, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                _remove_credential(policy, directory, filename)
            finally:
                os.close(directory)
        record.unlink()


def _remove_credential(policy, directory, filename):
    # Block every metadata version referring to this file, including old browser
    # drafts, before unlinking. Retry safely if the worker stops between writes.
    atomic_write(policy / "retired-credentials" / filename, "retired\n")
    policy_fd = os.open(policy, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(policy_fd)
    finally:
        os.close(policy_fd)
    try:
        os.unlink(filename, dir_fd=directory)
    except FileNotFoundError:
        pass
    os.fsync(directory)


def _cleanup_batches(folder):
    while True:
        if folder.is_dir() and not folder.is_symlink():
            with os.scandir(folder) as entries:
                while batch := list(islice(entries, CLEANUP_BATCH)):
                    yield [Path(entry.path) for entry in batch]
        yield []


def _expire_abandoned(batch, protected, runtime, policy, secrets, cutoff):
    if not batch:
        return
    protected_files = {p.secret_file for p in protected}
    directory = os.open(secrets, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for claim in batch:
            name = claim.name
            if (
                not GENERATED_CREDENTIAL.fullmatch(name)
                or "/run/secrets/" + name in protected_files
            ):
                continue
            if os.path.lexists(runtime / ("activated-" + name)):
                claim.unlink(missing_ok=True)
                continue
            # stat afresh; another provision request may have renewed the lease
            # since this directory batch was enumerated.
            try:
                info = claim.lstat()
            except FileNotFoundError:
                continue
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_size > 32
                or info.st_mtime > cutoff
            ):
                continue
            try:
                native = os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                claim.unlink()
                continue
            if (
                stat.S_ISREG(native.st_mode)
                and native.st_nlink == 1
                and native.st_uid == os.geteuid()
                and stat.S_IMODE(native.st_mode) == 0o600
                and claim.read_text() == str(native.st_ino)
            ):
                _remove_credential(policy, directory, name)
                claim.unlink()
    finally:
        os.close(directory)


def maintain_credentials(runtime, draft, policy, secrets, abandoned, replacements):
    # Lock order matches the ordinary activation/save paths. Fail closed if a
    # mount or either configuration is missing, unreadable or invalid.
    with (
        (runtime / "activation.lock").open("rb") as activation_lock,
        (draft.parent / ".lock").open("rb") as draft_lock,
        (policy / "provision.lock").open("a") as provision_lock,
    ):
        for lock in (activation_lock, draft_lock, provision_lock):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        active = parse(read_draft(runtime / "active.yml"))
        saved = parse(read_draft(draft))
        protected = active.profiles + saved.profiles
        _expire_abandoned(
            next(abandoned),
            protected,
            runtime,
            policy,
            secrets,
            time.time() - UNSAVED_GRACE,
        )
        _retire_replaced(active, protected, policy, secrets, next(replacements))


def retirement_loop():
    policy = Path("/policy")
    abandoned = _cleanup_batches(policy / "unactivated-credentials")
    replacements = _cleanup_batches(policy / "pending-replacements")
    while True:
        try:
            maintain_credentials(
                Path("/runtime"),
                Path("/drafts/config/draft.yml"),
                policy,
                Path("/run/secrets"),
                abandoned,
                replacements,
            )
        except Exception:
            log.debug("Could not maintain managed credentials")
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
