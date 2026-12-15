from pathlib import Path
import pytest
import yaml

from app import smtp


def test_web_admin_token_is_a_dedicated_readonly_mount():
    data = yaml.safe_load(Path("compose.yml").read_text())
    for service in data["services"].values():
        assert "SMTP_PASSWORD" not in service.get("environment", {})
        assert "MAILRELAY_ADMIN_TOKEN" not in service.get("environment", {})
    web = data["services"]["web"]
    assert web["networks"] == ["management"]
    assert web["ports"] == ["127.0.0.1:${WEB_PORT:-8080}:8080"]
    assert (
        data["networks"]["management"]["driver_opts"][
            "com.docker.network.bridge.enable_icc"
        ]
        == "false"
    )
    for name, service in data["services"].items():
        if name != "web":
            assert "management" not in service.get("networks", [])
            assert not any(
                "secrets/web" in str(mount) for mount in service.get("volumes", [])
            )
    volumes = web["volumes"]
    assert [mount for mount in volumes if "secrets" in str(mount)] == [
        {
            "type": "bind",
            "source": "./secrets/web",
            "target": "/run/mailrelay-auth",
            "read_only": True,
            "bind": {"create_host_path": False},
        }
    ]
    assert 'type:"password"' in Path("app/static/app.js").read_text()
    assert "profile.password" not in Path("app/static/app.js").read_text()
    assert "profiles: [standalone]" in Path("compose.yml").read_text()
    assert "secret_value" not in Path("app/static/app.js").read_text()


def test_runtime_roles_have_distinct_users_and_narrow_mounts():
    with pytest.raises(SystemExit, match="Explicit ingress"):
        smtp.main()
    services = yaml.safe_load(Path("compose.yml").read_text())["services"]
    assert len({services[n]["user"] for n in ("web", "broker", "relay", "egress")}) == 4
    assert services["broker"]["network_mode"] == "none"
    assert "./runtime:/runtime:ro" in services["web"]["volumes"]
    assert "./data:/drafts:ro" in services["broker"]["volumes"]
    assert "./data/config:/drafts/config:ro" in services["provisioner"]["volumes"]
    assert not any("secrets" in str(v) for v in services["broker"]["volumes"])


def test_web_has_no_command_execution_or_credential_store_code():
    source = Path("app/api.py").read_text()
    for forbidden in (
        "subprocess",
        "os.system",
        "stage_secret",
        "accounts.sqlite",
        "password_hash",
        "REPLICA_TOKENS_FILE",
    ):
        assert forbidden not in source


def test_no_custom_replica_secret_store_or_bearer_endpoint():
    assert not Path("compose.primary.yml").exists()
    assert not Path("compose.replica.yml").exists()
    assert "replica_tokens.json" not in Path("app/api.py").read_text()
    assert not Path("app/sync.py").exists()


def test_native_secret_file_rejects_broad_permissions(tmp_path):
    from types import SimpleNamespace

    path = tmp_path / "synthetic-secret"
    path.write_text(" synthetic-password ")
    profile = SimpleNamespace(secret_file=str(path))
    path.chmod(0o644)
    with pytest.raises(ValueError):
        smtp.read_secret(profile)
    path.chmod(0o600)
    assert smtp.read_secret(profile) == " synthetic-password "
