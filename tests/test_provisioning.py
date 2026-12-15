import json
import os
from pathlib import Path
import time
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
    tmp_path, config, monkeypatch, admin_token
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
    with TestClient(
        app, headers={**admin_token, "Origin": "https://testserver"}
    ) as client:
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


def test_remote_http_replacement_is_rejected(
    tmp_path, config, monkeypatch, admin_token
):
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
        headers={**admin_token, "Origin": "http://relay.example.org"},
    ) as client:
        result = client.post("/api/accounts", json=body)
        assert result.status_code == 403
        assert result.json()["error_code"] == "credential_transport_required"
        assert body["secret"] not in result.text


def test_cleanup_preserves_active_saved_fresh_and_previously_activated(
    tmp_path, config, monkeypatch
):
    from app.broker import activate
    from app.config import revision
    from app.provisioning import UNSAVED_GRACE, _cleanup_batches, maintain_credentials

    policy, secrets = setup_policy(tmp_path, config)
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "activation.lock").touch()
    active = runtime / "active.yml"
    draft = tmp_path / "draft.yml"
    (tmp_path / ".lock").touch()
    claims = policy / "unactivated-credentials"

    def staged(expired=True):
        body = update(config)
        body.pop("previous")
        result = set_account(body, policy, secrets)
        profile = Profile.model_validate(result["account"]["profile"])
        native = secrets / Path(profile.secret_file).name
        if expired:
            old = time.time() - UNSAVED_GRACE - 60
            os.utime(claims / native.name, (old, old))
        return config.model_copy(update={"profiles": [profile]}), native

    abandoned, orphan_file = staged()
    active_config, active_file = staged()
    saved_config, saved_file = staged()
    former_config, former_file = staged()
    _, fresh_file = staged(expired=False)
    _, link_file = staged()
    external = secrets / "operator_secret"
    external.write_text("synthetic-external")
    link_file.unlink()
    link_file.symlink_to(external)
    legacy = secrets / ("gui_smtp_" + "f" * 32)
    legacy.write_text("synthetic-pre-upgrade")
    resolver = PolicyResolver(policy / "accounts.yml")
    text = dump(former_config)
    draft.write_text(text)
    activate(
        {"job": "activate", "revision": revision(text)},
        draft,
        active,
        resolver,
        "standalone",
    )
    active.write_text(dump(active_config))
    draft.write_text(dump(saved_config))
    monkeypatch.setattr("app.provisioning.CLEANUP_BATCH", 2)
    batches = _cleanup_batches(claims)
    replacements = _cleanup_batches(policy / "pending-replacements")
    with (runtime / "activation.lock").open("rb") as held:
        import fcntl

        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(BlockingIOError):
            maintain_credentials(runtime, draft, policy, secrets, batches, replacements)
    assert orphan_file.exists()
    for _ in range(5):
        maintain_credentials(runtime, draft, policy, secrets, batches, replacements)
    assert not orphan_file.exists()
    for item in (active_file, saved_file, former_file, fresh_file, external, legacy):
        assert item.is_file()
    assert link_file.is_symlink()
    with pytest.raises(ValueError, match="Credential retired"):
        resolver.check(abandoned)


def test_cleanup_fails_closed_when_saved_draft_cannot_be_read(tmp_path, config):
    from app.provisioning import _cleanup_batches, maintain_credentials

    policy, secrets = setup_policy(tmp_path, config)
    runtime = tmp_path
    (runtime / "activation.lock").touch()
    (runtime / ".lock").touch()
    (runtime / "active.yml").write_text(dump(config))
    set_account(update(config), policy, secrets)
    draft = runtime / "draft.yml"
    batches = _cleanup_batches(policy / "unactivated-credentials")
    replacements = _cleanup_batches(policy / "pending-replacements")
    for contents in (None, "invalid config"):
        if contents:
            draft.write_text(contents)
        with pytest.raises((OSError, ValueError)):
            maintain_credentials(runtime, draft, policy, secrets, batches, replacements)
    assert len(list(secrets.iterdir())) == 1


def test_expired_generated_binding_cannot_be_saved(tmp_path, config, monkeypatch):
    from app.config import revision
    from app.store import Store

    policy, secrets = setup_policy(tmp_path, config)
    store = Store(tmp_path / "drafts")
    store.save(dump(config), revision(""))
    result = set_account(update(config), policy, secrets)
    profile = Profile.model_validate(result["account"]["profile"])
    changed = config.model_copy(update={"profiles": [profile]})
    retired = policy / "retired-credentials"
    retired.mkdir()
    (retired / Path(profile.secret_file).name).touch()

    def metadata(payload):
        from app.bindings import resolve_account

        with pytest.raises(ValueError, match="Credential retired"):
            resolve_account(
                Profile.model_validate(payload["profile"]), policy / "accounts.yml"
            )
        raise Rejected("validation_failed")

    monkeypatch.setattr("app.provisioning.client", metadata)
    with pytest.raises(ValueError, match="Invalid generated account binding"):
        store.save(dump(changed), revision(dump(config)))
    assert store.read()["yaml"] == dump(config)
