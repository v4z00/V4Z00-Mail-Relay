import copy
import pytest
from app.config import Config, parse, dump
from app.store import Store, Conflict


def test_roundtrip_and_host_identity(config):
    assert parse(dump(config)) == config
    assert config.find_host("127.0.0.1").id == "host"
    assert config.find_host("::ffff:127.0.0.1").id == "host"
    assert config.find_host("192.0.2.1") is None


@pytest.mark.parametrize(
    "payload",
    [
        "!!python/object/apply:os.system ['id']",
        "a: &a [*a]",
        "a: 1\na: 2",
        "a: " + "[" * 40 + "1" + "]" * 40,
        "a: " + "x" * 131072,
    ],
)
def test_reject_unsafe_yaml(payload):
    with pytest.raises(Exception):
        parse(payload)


@pytest.mark.parametrize(
    "change",
    [
        lambda c: c["hosts"].append(copy.deepcopy(c["hosts"][0]) | {"id": "other"}),
        lambda c: c["hosts"][0].update(networks=["0.0.0.0/0"]),
        lambda c: c["hosts"][0].update(networks=["192.0.2.4/24"]),
        lambda c: c["hosts"][0].update(
            sender="a@example.org\r\nBcc: victim@example.org"
        ),
        lambda c: c["hosts"][0].update(profile="missing"),
        lambda c: c["profiles"][0].update(
            username="user@example.org", secret_file="/etc/passwd"
        ),
        lambda c: c.update(unknown="ignored?"),
    ],
)
def test_reject_invalid_configuration(config, change):
    data = config.model_dump()
    change(data)
    with pytest.raises(ValueError):
        Config.model_validate(data)


def test_store_conflict_and_history(tmp_path, text):
    store = Store(tmp_path)
    old = store.read()["revision"]
    saved = store.save(text, old)
    with pytest.raises(Conflict):
        store.save(text, old)
    assert not (tmp_path / "active.yml").exists()
    assert (tmp_path / "history" / f"{saved['revision']}.yml").read_text() == saved[
        "yaml"
    ]
    assert (tmp_path / "draft.yml").stat().st_mode & 0o777 == 0o600


def test_invalid_save_does_not_replace_existing(tmp_path, text):
    store = Store(tmp_path)
    saved = store.save(text, store.read()["revision"])
    with pytest.raises(ValueError):
        store.save("{}", saved["revision"])
    assert store.read() == saved
