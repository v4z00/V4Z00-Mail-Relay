import pytest
from app.bindings import Bindings
from app.broker import activate, read_draft
from app.config import dump, revision


@pytest.fixture
def bindings(config):
    return Bindings.model_validate(
        {
            "accounts": [
                {
                    "profile": config.profiles[0].model_dump(),
                    "networks": ["127.0.0.1/32"],
                    "senders": ["host@example.org"],
                    "recipients": ["test@example.org"],
                }
            ]
        }
    )


def test_binding_blocks_credential_exfiltration_and_permission_expansion(
    config, bindings
):
    bindings.check(config)
    for field, value in [
        ("server", "evil.example.org"),
        ("secret_file", "/run/secrets/another"),
        ("username", "another"),
    ]:
        changed = config.model_copy(deep=True)
        setattr(changed.profiles[0], field, value)
        with pytest.raises(ValueError):
            bindings.check(changed)
    changed = config.model_copy(deep=True)
    changed.hosts[0].networks = ["192.0.2.0/24"]
    with pytest.raises(ValueError):
        bindings.check(changed)
    changed.hosts[0].networks = ["127.0.0.1/32"]
    changed.hosts[0].sender = "attacker@example.org"
    with pytest.raises(ValueError):
        bindings.check(changed)
    with pytest.raises(ValueError):
        bindings.delivery(config.profiles[0], "host@example.org", "evil@example.org")


def test_activation_uses_fixed_jobs_digest_and_operator_policy(
    tmp_path, config, bindings
):
    draft, active = tmp_path / "draft", tmp_path / "active"
    text = dump(config)
    draft.write_text(text)
    request = {"job": "activate", "revision": revision(text)}
    assert activate(request, draft, active, bindings, "standalone")["ok"]
    assert active.read_text() == text
    for bad in [
        dict(request, path="/etc/passwd"),
        dict(request, job="shell"),
        dict(request, revision="0" * 64),
        {"job": "activate", "revision": '{{ lookup("pipe", "id") }}'},
    ]:
        with pytest.raises(ValueError):
            activate(bad, draft, active, bindings, "standalone")
    with pytest.raises(ValueError):
        activate(request, draft, active, bindings, "ansible")
    draft.unlink()
    draft.symlink_to(active)
    with pytest.raises(OSError):
        read_draft(draft)


def test_draft_parent_symlink_is_rejected(tmp_path, text):
    private = tmp_path / "private"
    private.mkdir()
    (private / "draft.yml").write_text(text)
    (tmp_path / "config").symlink_to(private, target_is_directory=True)
    with pytest.raises(OSError):
        read_draft(tmp_path / "config/draft.yml")
