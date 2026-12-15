import hmac
import ipaddress
import json
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .audit import Audit
from .config import Config, dump, parse
from .provisioning import AccountUpdate, Rejected
from .store import Store, Conflict

ADMIN_HEADER = "X-Mailrelay-Admin-Token"
ADMIN_ACTOR = "admin"


def read_admin_token():
    """Accept only a private regular file owned by the web process UID."""
    path = os.environ.get(
        "MAILRELAY_ADMIN_TOKEN_FILE", "/run/mailrelay-auth/admin_token"
    )
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid()
        ):
            raise ValueError("Invalid web admin token file permissions")
        token = stream.read(66)
    if not re.fullmatch(rb"[0-9a-f]{64}\n?", token):
        raise ValueError("Invalid web admin token file format")
    return token.removesuffix(b"\n")


def create_app(root=None, origin=None):
    root = Path(root or os.environ.get("MAILRELAY_DATA", "/data"))
    origin = origin or os.environ.get("PUBLIC_ORIGIN", "http://127.0.0.1:8080")
    parsed_origin = urlsplit(origin)
    if (
        parsed_origin.scheme not in ("http", "https")
        or not parsed_origin.hostname
        or parsed_origin.path
        or parsed_origin.username is not None
        or parsed_origin.query
        or parsed_origin.fragment
    ):
        raise ValueError("PUBLIC_ORIGIN muss eine HTTP(S)-Origin ohne Pfad sein")
    secure_origin = parsed_origin.scheme == "https" or parsed_origin.hostname in (
        "localhost",
        "127.0.0.1",
        "::1",
    )
    store = Store(root / "config")
    audit = Audit(root / "audit.sqlite3")
    trusted_proxies = [
        ipaddress.ip_network(v.strip(), strict=True)
        for v in os.environ.get("TRUSTED_PROXY_CIDRS", "").split(",")
        if v.strip()
    ]
    management = os.environ.get("MANAGEMENT_MODE", "standalone")
    if management not in ("standalone", "ansible"):
        raise ValueError("MANAGEMENT_MODE muss standalone oder ansible sein")
    replica = bool(os.environ.get("REPLICA_URL"))
    readonly_flag = os.environ.get("WEB_READ_ONLY", "false").lower()
    if readonly_flag not in ("true", "false"):
        raise ValueError("WEB_READ_ONLY muss true oder false sein")
    readonly = management == "ansible" or replica or readonly_flag == "true"
    source = Path(os.environ.get("ANSIBLE_CONFIG", "/managed/active.yml"))
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.audit, app.state.store = audit, store
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[parsed_origin.hostname, "localhost", "127.0.0.1"],
    )

    def failure(error_code, status=400):
        # Stable machine codes; the UI localises them without exposing raw errors.
        return JSONResponse(
            {"error": error_code, "error_code": error_code}, status_code=status
        )

    @app.middleware("http")
    async def security(request: Request, next_handler):
        response = await authorize(request, next_handler)
        response.headers.update(
            {
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
            }
        )
        if parsed_origin.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    async def authorize(request, next_handler):
        path = request.scope["path"]
        if request.method in ("GET", "HEAD") and (
            path in ("/", "/health") or path.startswith("/static/")
        ):
            return await next_handler(request)

        try:
            expected_token = read_admin_token()
        except (OSError, ValueError):
            return failure("admin_auth_unavailable", 503)
        provided = request.headers.getlist(ADMIN_HEADER)
        if len(provided) != 1 or not hmac.compare_digest(
            provided[0].encode("latin-1"), expected_token
        ):
            return failure("admin_auth_required", 401)
        if not secure_origin:
            return failure("credential_transport_required", 403)
        if (
            readonly
            and path.startswith("/api/")
            and request.method not in ("GET", "HEAD")
        ):
            return failure("read_only", 423)
        if request.method not in ("GET", "HEAD"):
            if (
                request.headers.get("origin") != origin
                or request.headers.get("content-type", "").split(";")[0]
                != "application/json"
            ):
                return failure("origin_forbidden", 403)
            try:
                size = int(request.headers.get("content-length", "0"))
            except ValueError:
                size = 262145
            if size > 262144:
                return failure("payload_too_large", 413)
            chunks, total = [], 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > 262144:
                    return failure("payload_too_large", 413)
                chunks.append(chunk)
            # Populate Starlette's normal body cache after a bounded stream read.
            request._body = b"".join(chunks)
        request.state.actor = ADMIN_ACTOR
        request.state.attributed = False
        if request.client:
            try:
                peer = ipaddress.ip_address(request.client.host)
                trusted = any(peer in network for network in trusted_proxies)
            except ValueError:
                trusted = False
            claimed = request.headers.getlist("x-remote-user")
            if (
                trusted
                and len(claimed) == 1
                and 1 <= len(claimed[0]) <= 80
                and claimed[0].isprintable()
            ):
                request.state.actor = claimed[0]
                request.state.attributed = True
        return await next_handler(request)

    def error_response(exc, code=400):
        error_code = (
            "invalid_yaml" if isinstance(exc, yaml.YAMLError) else "validation_failed"
        )
        return failure(error_code, code)

    for exception in (
        ValueError,
        ValidationError,
        yaml.YAMLError,
        RequestValidationError,
    ):

        async def handle_error(request, exc):
            return error_response(exc)

        app.add_exception_handler(exception, handle_error)

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return failure("revision_conflict", 409)

    @app.exception_handler(OSError)
    async def storage_error(request, exc):
        return failure("storage_unavailable", 503)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/api/me")
    def me(request: Request):
        return {
            "display_name": request.state.actor,
            "attributed": request.state.attributed,
            "access": "admin-token",
        }

    @app.get("/api/config")
    def config():
        from .config import revision

        if management == "ansible":
            text = source.read_text() if source.is_file() else ""
            draft = active = {"yaml": text, "revision": revision(text)}
        else:
            draft = store.read()
            active_path = Path("/runtime/active.yml")
            text = active_path.read_text() if active_path.is_file() else ""
            active = {"yaml": text, "revision": revision(text)}
        return {
            "draft": draft,
            "active_revision": active["revision"],
            "config": parse(draft["yaml"]).model_dump() if draft["yaml"] else None,
            "activation_available": Path("/ipc/activate.sock").exists()
            and not readonly,
            "account_editing_available": Path("/account-ipc/accounts.sock").exists()
            and not readonly,
            "management": management,
            "read_only": readonly,
            "source_type": "ansible"
            if management == "ansible"
            else "replica"
            if replica
            else "standalone",
            "source": "Ansible"
            if management == "ansible"
            else "Replica (nur lesend)"
            if replica
            else "Lokale YAML / Webverwaltung",
        }

    @app.post("/api/validate")
    def validate(body: dict):
        config = (
            parse(body["yaml"])
            if isinstance(body.get("yaml"), str)
            else Config.model_validate(body.get("config"))
        )
        return {"yaml": dump(config), "config": config.model_dump()}

    @app.get("/api/bundle")
    def bundle():
        import io
        import zipfile

        data = config()["config"]
        if data is None:
            raise ValueError("Noch keine Konfiguration vorhanden")
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "relay.yml",
                yaml.safe_dump(
                    {
                        k: data[k]
                        for k in ("schema_version", "hostname", "default_profile")
                    },
                    sort_keys=False,
                ),
            )
            archive.writestr(
                "hosts.yml",
                yaml.safe_dump(data["hosts"], sort_keys=False, allow_unicode=True),
            )
            for profile in data["profiles"]:
                archive.writestr(
                    f"profiles/{profile['id']}.yml",
                    yaml.safe_dump(profile, sort_keys=False, allow_unicode=True),
                )
        return Response(
            stream.getvalue(),
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="mailrelay-config.zip"'
            },
        )

    @app.post("/api/config")
    def save(request: Request, body: dict):
        if not isinstance(body.get("yaml"), str) or not isinstance(
            body.get("revision"), str
        ):
            raise ValueError("YAML und Revision fehlen")
        saved = store.save(body["yaml"], body["revision"])
        audit.record(request.state.actor, "config.save", saved["revision"])
        return saved

    @app.post("/api/activate")
    def activate(request: Request, body: dict):
        from .broker import client

        if set(body) != {"revision"} or not isinstance(body["revision"], str):
            raise ValueError("Invalid revision")
        try:
            result = client(body["revision"])
        except (OSError, ValueError):
            return failure("activation_blocked", 503)
        if not result.get("ok"):
            return failure("activation_blocked", 503)
        audit.record(request.state.actor, "config.activate", result["revision"])
        return result

    @app.get("/api/accounts/{account_id}")
    def account_metadata(account_id: str):
        from .provisioning import client as provision

        data = config()["config"]
        profile = next(
            (p for p in (data or {}).get("profiles", []) if p["id"] == account_id), None
        )
        if not profile:
            return failure("not_found", 404)
        if management == "ansible" or not Path("/account-ipc/accounts.sock").exists():
            # The active YAML is safe to read, but no secret path is opened here.
            return {
                "ok": True,
                "account": {
                    "profile": profile,
                    "networks": [],
                    "senders": [],
                    "recipients": [],
                },
                "credential_configured": bool(profile["secret_file"]),
                "read_only": True,
            }
        try:
            from .bindings import Account

            result = provision({"job": "account-metadata", "profile": profile})
            return {
                "ok": True,
                "account": Account.model_validate(result["account"]).model_dump(),
                "credential_configured": bool(result.get("credential_configured")),
            }
        except (Rejected, OSError, ValueError):
            return failure("storage_unavailable", 503)

    @app.post("/api/accounts")
    def set_account(request: Request, body: dict):
        # A credential is accepted only for this write; it is never added to the
        # UI store, history, audit or returned model. The worker owns native files.
        from .provisioning import client as provision

        if set(body) != {"profile", "networks", "senders", "recipients", "secret"}:
            raise ValueError("Invalid account request")
        current = config()
        data = current["config"]
        if not data:
            raise ValueError("Initialize configuration first")
        if not isinstance(body["profile"], dict):
            raise ValueError("Invalid account metadata")
        previous = next(
            (p for p in data["profiles"] if p["id"] == body["profile"].get("id")), None
        )
        operation = AccountUpdate.model_validate(
            {**body, "job": "set-account", "previous": previous}
        )
        payload = operation.model_dump(exclude={"secret"})
        payload["secret"] = (
            operation.secret.get_secret_value() if operation.secret else None
        )
        try:
            result = provision(payload)
        except Rejected as exc:
            return failure(exc.code, 400 if exc.code != "read_only" else 423)
        except (OSError, ValueError):
            return failure("storage_unavailable", 503)
        # Only safe account metadata is recorded or sent back. Saving/activation
        # still uses the ordinary revision/CAS flow; old live bindings remain valid.
        audit.record(
            request.state.actor, "account.provision", result["account"]["profile"]["id"]
        )
        from .bindings import Account

        return {
            "ok": True,
            "account": Account.model_validate(result["account"]).model_dump(),
            "credential_configured": bool(result.get("credential_configured")),
        }

    @app.get("/api/history")
    def history():
        return audit.history()

    @app.get("/api/revisions/{digest}")
    def snapshot(digest: str):
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Ungültige Revision")
        path = store.root / "history" / f"{digest}.yml"
        if not path.is_file():
            return failure("not_found", 404)
        return {"yaml": path.read_text()}

    @app.get("/api/status")
    def status():
        import time

        path = Path(os.environ.get("MAILRELAY_STATUS", "/status")) / "node.json"
        if not path.is_file():
            return {"state": "unknown", "message": "Noch kein Maildienst gemeldet"}
        try:
            data = json.loads(path.read_text())
            safe = {
                key: data[key]
                for key in ("at", "state", "revision", "node", "ha_mode", "queue_count")
                if key in data
            }
            if not isinstance(safe.get("at"), (int, float)) or safe.get(
                "state"
            ) not in ("ready", "not_ready"):
                raise ValueError("Invalid status")
            safe["stale"] = time.time() - safe["at"] > 15
            return safe
        except (ValueError, KeyError, OSError):
            return {"state": "unknown", "message": "Status nicht lesbar"}

    static = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/")
    def index():
        return FileResponse(static / "index.html")

    return app
