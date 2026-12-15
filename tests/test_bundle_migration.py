import io
import zipfile
import json
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.bundle import export_bundle, compile_bundle
from app.config import parse
from tools.migration import migrate


def legacy():
    return {
        "postfix_relay_host": "smtp.example.org",
        "postfix_relay_port": 587,
        "postfix_relay_user": "synthetic-user",
        "postfix_relay_password": "synthetic-private-password",
        "postfix_mail_domain": "example.org",
        "postfix_sender_aliases": {"node": "monitor"},
        "hosts": [{"name": "node", "ip": "192.0.2.10"}],
    }


def test_split_config_roundtrip_and_no_path_includes(tmp_path, config):
    export_bundle(config, tmp_path)
    assert compile_bundle(tmp_path) == config
    assert (tmp_path / "profiles/smtp.yml").is_file()
    (tmp_path / "relay.yml").write_text("include: /etc/passwd\n")
    with pytest.raises(ValueError):
        compile_bundle(tmp_path)


def test_migration_preview_apply_and_changed_secret(tmp_path):
    root = tmp_path / "private"
    source = legacy()
    plan = migrate(source, root, "relay.example.org")
    assert plan["state"] == "planned" and not (root / "mailrelay.yml").exists()
    assert source["postfix_relay_password"] not in json.dumps(plan)
    changed = {**source, "postfix_relay_password": "changed-synthetic-password"}
    with pytest.raises(ValueError):
        migrate(changed, root, "relay.example.org", plan["plan_sha256"])
    result = migrate(source, root, "relay.example.org", plan["plan_sha256"])
    assert result["state"] == "exported" and not result["legacy_clients_changed"]
    assert (root / "secrets/migrated_smtp_password").read_text() == source[
        "postfix_relay_password"
    ]
    assert (root / "secrets/migrated_smtp_password").stat().st_mode & 0o777 == 0o600
    config = parse((root / "mailrelay.yml").read_text())
    assert config.hosts[0].sender == "monitor@example.org"
    assert source["postfix_relay_password"] not in (root / "mailrelay.yml").read_text()
    assert compile_bundle(root) == config
    migrate(source, root, "relay.example.org", plan["plan_sha256"])
    assert list((root / "backups").glob("*/secrets/migrated_smtp_password"))


def test_migration_rejects_duplicate_nat_sources(tmp_path):
    source = legacy()
    source["hosts"].append({"name": "other", "ip": "192.0.2.10"})
    with pytest.raises(ValueError):
        migrate(source, tmp_path / "private", "relay.example.org")


@pytest.mark.parametrize("linked_directory", ("secrets", "backups"))
def test_migration_rejects_linked_secret_and_backup_directories(
    tmp_path, linked_directory
):
    root = tmp_path / "private"
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    source = legacy()
    hostname = "relay.example.org"
    digest = migrate(source, root, hostname)["plan_sha256"]
    if linked_directory == "backups":
        migrate(source, root, hostname, digest)
    (root / linked_directory).symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="private"):
        migrate(source, root, hostname, digest)
    assert not list(outside.iterdir())


def test_migration_cli_rejection_does_not_echo_input(tmp_path):
    canary = "synthetic-migration-canary-must-not-echo"
    source = {**legacy(), "postfix_relay_port": canary}
    result = subprocess.run(
        [
            sys.executable,
            "tools/migration.py",
            "--source-stdin",
            "--destination",
            str(tmp_path / "private"),
            "--relay-hostname",
            "relay.example.org",
        ],
        input=json.dumps(source),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert not result.stdout
    assert "Migration rejected." in result.stderr
    assert canary not in result.stderr
    assert source["postfix_relay_password"] not in result.stderr


def test_ui_has_no_secret_read_or_write_api(tmp_path, monkeypatch, admin_token):
    folder = tmp_path / "secrets"
    monkeypatch.setenv("ACCOUNT_SECRETS_DIR", str(folder))
    with TestClient(
        create_app(tmp_path / "data", "https://testserver"),
        headers={**admin_token, "Origin": "https://testserver"},
    ) as client:
        assert (
            client.post(
                "/api/secrets/smtp",
                json={"value": "synthetic-password", "kind": "smtp"},
            ).status_code
            == 404
        )
        assert client.get("/api/secrets/smtp").status_code == 404
        assert not folder.exists()
        assert client.get("/api/config").json()["activation_available"] is False


def test_bundle_download_has_individual_accounts_and_no_credentials(
    tmp_path, text, admin_token
):
    app = create_app(tmp_path, "https://testserver")
    with TestClient(
        app, headers={**admin_token, "Origin": "https://testserver"}
    ) as client:
        rev = client.get("/api/config").json()["draft"]["revision"]
        assert (
            client.post("/api/config", json={"yaml": text, "revision": rev}).status_code
            == 200
        )
        response = client.get("/api/bundle")
        assert response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert set(archive.namelist()) == {
                "relay.yml",
                "hosts.yml",
                "profiles/smtp.yml",
            }


def test_ansible_mode_blocks_secret_staging(tmp_path, monkeypatch, admin_token):
    monkeypatch.setenv("MANAGEMENT_MODE", "ansible")
    with TestClient(
        create_app(tmp_path, "https://testserver"),
        headers={**admin_token, "Origin": "https://testserver"},
    ) as client:
        assert (
            client.post(
                "/api/secrets/smtp",
                json={"value": "synthetic-password", "kind": "smtp"},
            ).status_code
            == 423
        )
