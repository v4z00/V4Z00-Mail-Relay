from pathlib import Path
import pytest
import yaml

from app import smtp


def test_no_plaintext_secret_environment_or_web_secret_mount():
    data = yaml.safe_load(Path("compose.yml").read_text())
    for service in data["services"].values():
        assert "SMTP_PASSWORD" not in service.get("environment", {})
    volumes = data["services"]["web"].get("volumes", [])
    assert not any("secrets" in str(mount) for mount in volumes)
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
    for name in ("web", "broker"):
        assert not any("secrets" in v for v in services[name]["volumes"])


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
