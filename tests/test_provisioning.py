import json
from pathlib import Path
import pytest
import yaml
from fastapi.testclient import TestClient
from app.api import create_app
from app.bindings import Account, PolicyResolver, profile_digest
from app.config import Profile, dump
from app.provisioning import set_account, Rejected, AccountUpdate


def setup_policy(tmp_path, config):
    policy = tmp_path / "policy"
    policy.mkdir()
    secrets = tmp_path / "secrets"
    secrets.mkdir(mode=0o700)
    account = Account(
        profile=config.profiles[0],
        networks=["127.0.0.1/32"],
        senders=["host@example.org"],
    )
    (policy / "accounts.yml").write_text(
        yaml.safe_dump({"accounts": [account.model_dump()]})
    )
    return policy, secrets


def update(config, secret="synthetic-once-only-password"):
    profile = config.profiles[0].model_dump(exclude={"secret_file", "binding_version"})
    profile["username"] = "account@example.org"
    return dict(
        job="set-account",
        profile=profile,
        previous=config.profiles[0].model_dump(),
        networks=["127.0.0.1/32"],
        senders=["host@example.org"],
        recipients=[],
        secret=secret,
    )


def test_replacement_is_native_private_and_never_in_metadata(tmp_path, config):
    policy, secrets = setup_policy(tmp_path, config)
    body = update(config)
    result = set_account(body, policy, secrets)
    profile = Profile.model_validate(result["account"]["profile"])
    native = secrets / Path(profile.secret_file).name
    assert native.read_text() == body["secret"]
    assert native.stat().st_mode & 0o777 == 0o600
    assert body["secret"] not in json.dumps(result)
    metadata = (
        policy / "account-versions" / profile.id / (profile_digest(profile) + ".yml")
    )
    assert body["secret"] not in metadata.read_text()
    changed = config.model_copy(deep=True)
    changed.profiles = [profile]
    PolicyResolver(policy / "accounts.yml").check(changed)
    # The old live configuration remains usable until the ordinary activation.
    PolicyResolver(policy / "accounts.yml").check(config)
    with pytest.raises(ValueError):
        PolicyResolver(policy / "accounts.yml", False).check(changed)


def test_endpoint_change_requires_replacement_and_cannot_select_a_secret_path(
    tmp_path, config
):
    policy, secrets = setup_policy(tmp_path, config)
    first = set_account(update(config), policy, secrets)
    previous = first["account"]["profile"]
    body = update(config, None)
    body["previous"] = previous
    body["profile"]["server"] = "credential-exfiltration.invalid"
    with pytest.raises(Rejected, match="credential_required"):
        set_account(body, policy, secrets)
    body["profile"]["secret_file"] = "/run/secrets/legacy_password"
    with pytest.raises(Rejected, match="validation_failed"):
        set_account(body, policy, secrets)
    assert len(list(secrets.iterdir())) == 1


def test_nonsecret_edits_do_not_require_secret_read_or_rotation(tmp_path, config):
    policy, secrets = setup_policy(tmp_path, config)
    first = set_account(update(config), policy, secrets)
    body = update(config, None)
    body["previous"] = first["account"]["profile"]
    body["profile"]["name"] = "Renamed account"
    second = set_account(body, policy, secrets)
    assert (
        second["account"]["profile"]["secret_file"]
        == first["account"]["profile"]["secret_file"]
    )
    assert len(list(secrets.iterdir())) == 1


def test_ansible_rejects_even_well_formed_replacement_before_any_file_access(
    tmp_path, config
):
    with pytest.raises(Rejected, match="read_only"):
        set_account(
            update(config),
            tmp_path / "absent",
            tmp_path / "absent",
            management="ansible",
        )
    assert not list(tmp_path.iterdir())


def test_ui_response_history_and_errors_do_not_return_secret(
    tmp_path, config, monkeypatch
):
    from app.config import revision

    app = create_app(tmp_path / "data", "https://testserver")
    text = dump(config)
    app.state.store.save(text, revision(""))
    canary = "synthetic-http-secret-never-return"

    def provision(payload):
        assert payload["secret"] == canary
        result = {
            "ok": True,
            "account": Account(
                profile=config.profiles[0],
                networks=["127.0.0.1/32"],
                senders=["host@example.org"],
            ).model_dump(),
            "credential_configured": True,
        }
        return result

    monkeypatch.setattr("app.provisioning.client", provision)
    body = update(config, canary)
    body.pop("job")
    body.pop("previous")
    with TestClient(app, headers={"Origin": "https://testserver"}) as client:
        response = client.post("/api/accounts", json=body)
        assert response.status_code == 200 and canary not in response.text
        for path in ("config", "history", "bundle"):
            assert canary.encode() not in client.get("/api/" + path).content
        assert not any(
            canary in p.read_text() for p in (tmp_path / "data").rglob("*.yml")
        )
        assert (
            client.post(
                "/api/accounts", json={**body, "path": "/etc/passwd"}
            ).status_code
            == 400
        )
        assert client.get("/api/secrets/smtp").status_code == 404
    assert canary not in repr(AccountUpdate.model_validate(update(config, canary)))


def test_old_gui_credential_is_removed_only_after_activation(tmp_path, config):
    from app.provisioning import retire_replaced

    policy, secrets = setup_policy(tmp_path, config)
    first = set_account(update(config), policy, secrets)
    profile1 = Profile.model_validate(first["account"]["profile"])
    native1 = secrets / Path(profile1.secret_file).name
    live1 = config.model_copy(deep=True)
    live1.profiles = [profile1]
    retire_replaced(live1, policy, secrets)
    with pytest.raises(ValueError):
        PolicyResolver(policy / "accounts.yml").check(config)
    body = update(config, "synthetic-replacement-two")
    body["previous"] = profile1.model_dump()
    second = set_account(body, policy, secrets)
    profile2 = Profile.model_validate(second["account"]["profile"])
    retire_replaced(live1, policy, secrets)
    assert native1.exists()
    live2 = config.model_copy(deep=True)
    live2.profiles = [profile2]
    retire_replaced(live2, policy, secrets)
    assert not native1.exists()
    assert (
        secrets / Path(profile2.secret_file).name
    ).read_text() == "synthetic-replacement-two"
    with pytest.raises(ValueError):
        PolicyResolver(policy / "accounts.yml").check(live1)
    PolicyResolver(policy / "accounts.yml").check(live2)


def test_remote_http_replacement_is_rejected(tmp_path, config, monkeypatch):
    from app.config import revision

    app = create_app(tmp_path / "data", "http://relay.example.org")
    app.state.store.save(dump(config), revision(""))
    monkeypatch.setattr(
        "app.provisioning.client", lambda *_: pytest.fail("IPC must not be called")
    )
    body = update(config)
    body.pop("job")
    body.pop("previous")
    with TestClient(
        app,
        base_url="http://relay.example.org",
        headers={"Origin": "http://relay.example.org"},
    ) as client:
        result = client.post("/api/accounts", json=body)
        assert result.status_code == 403
        assert result.json()["error_code"] == "credential_transport_required"
        assert body["secret"] not in result.text
