"""Operator-only environment bootstrap. Never reads or accepts secret values."""

import os
from pathlib import Path
import yaml
from app.config import Config, dump


def main():
    root = Path("/bootstrap")
    if os.geteuid() != 0 or not root.is_dir():
        raise SystemExit(
            "Run as operator with the stack directory mounted at /bootstrap"
        )
    for key in (
        "SMTP_PASSWORD",
        "SMTP_SECRET",
        "CLIENT_SECRET",
        "OAUTH_TOKEN",
        "MAILRELAY_ADMIN_TOKEN",
    ):
        if key in os.environ:
            raise SystemExit(
                "Secret ENV values forbidden; provision a native file instead"
            )
    if (root / "managed/active.yml").exists() or (
        root / "policy/accounts.yml"
    ).exists():
        raise SystemExit("Existing configuration retained; bootstrap is one-time only")
    profile = dict(
        id="primary",
        name="Primary SMTP",
        kind="smtp",
        server=os.environ.get("SMTP_HOST", "smtp.invalid"),
        port=int(os.environ.get("SMTP_PORT", "587")),
        security=os.environ.get("SMTP_SECURITY", "starttls"),
        username=os.environ.get("SMTP_USERNAME", ""),
        secret_file=os.environ.get("SMTP_PASSWORD_FILE", "/run/secrets/smtp_password")
        if os.environ.get("SMTP_USERNAME")
        else "",
    )
    config = Config.model_validate(
        dict(
            hostname=os.environ.get("RELAY_HOSTNAME", "relay.example.org"),
            default_profile="primary",
            profiles=[profile],
            hosts=[],
        )
    )
    sender = os.environ.get("MAIL_FROM", "relay@example.org")
    from app.config import mailbox

    mailbox(sender)
    networks = os.environ.get("ALLOWED_NETWORKS", "127.0.0.1/32").split(",")
    import ipaddress

    for net in networks:
        if ipaddress.ip_network(net, strict=True).prefixlen == 0:
            raise SystemExit("Global network not permitted")
    for name, uid, gid, mode in [
        ("", 0, 0, 0o755),
        ("data", 11001, 11011, 0o2750),
        ("data/config", 11001, 11011, 0o2750),
        ("runtime", 11002, 11010, 0o750),
        ("ipc", 11002, 11011, 0o750),
        ("status", 11003, 11011, 0o750),
        ("managed", 0, 11010, 0o750),
        ("policy", 11004, 11010, 0o750),
        ("account-ipc", 11004, 11011, 0o750),
        ("secrets", 0, 0, 0o711),
        ("secrets/egress", 11004, 11010, 0o700),
        ("secrets/web", 0, 0, 0o711),
    ]:
        path = root / name
        if path.is_symlink():
            raise SystemExit("Symlink directory rejected")
        path.mkdir(exist_ok=True)
        os.chown(path, uid, gid)
        path.chmod(mode)

    def write(name, text, uid, gid):
        path = root / name
        with path.open("x") as stream:
            stream.write(text)
        os.chown(path, uid, gid)
        path.chmod(0o640)

    write("managed/active.yml", dump(config), 0, 11010)
    write("data/config/draft.yml", dump(config), 11001, 11011)
    write(
        "policy/accounts.yml",
        yaml.safe_dump(
            {
                "accounts": [
                    {
                        "profile": config.profiles[0].model_dump(),
                        "networks": networks,
                        "senders": [sender],
                        "recipients": [],
                    }
                ]
            }
        ),
        0,
        11010,
    )
    print(
        "Initialized operator policy and empty host rules. Provision TLS and provider files, and the admin token file before enabling web. No secrets imported; no hosts authorized."
    )


if __name__ == "__main__":
    main()
