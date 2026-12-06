import io
import zipfile
import json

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


def test_ui_has_no_secret_read_or_write_api(tmp_path, monkeypatch):
    folder = tmp_path / "secrets"
    monkeypatch.setenv("ACCOUNT_SECRETS_DIR", str(folder))
    with TestClient(
        create_app(tmp_path / "data", "http://testserver"),
        headers={"Origin": "http://testserver"},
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


def test_bundle_download_has_individual_accounts_and_no_credentials(tmp_path, text):
    app = create_app(tmp_path, "http://testserver")
    with TestClient(app, headers={"Origin": "http://testserver"}) as client:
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


def test_ansible_mode_blocks_secret_staging(tmp_path, monkeypatch):
    monkeypatch.setenv("MANAGEMENT_MODE", "ansible")
    with TestClient(
        create_app(tmp_path, "http://testserver"),
        headers={"Origin": "http://testserver"},
    ) as client:
        assert (
            client.post(
                "/api/secrets/smtp",
                json={"value": "synthetic-password", "kind": "smtp"},
            ).status_code
            == 423
        )
