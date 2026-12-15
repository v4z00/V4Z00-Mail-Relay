import pytest
from app.api import ADMIN_HEADER
from app.config import Config, dump


@pytest.fixture
def admin_token(tmp_path, monkeypatch):
    path = tmp_path / "admin_token"
    token = "0123456789abcdef" * 4
    path.touch(mode=0o600)
    path.write_text(token + "\n")
    monkeypatch.setenv("MAILRELAY_ADMIN_TOKEN_FILE", str(path))
    return {ADMIN_HEADER: token}


@pytest.fixture
def config():
    return Config.model_validate(
        {
            "hostname": "relay.example.org",
            "default_profile": "smtp",
            "profiles": [
                {
                    "id": "smtp",
                    "name": "Test",
                    "kind": "smtp",
                    "server": "smtp.example.org",
                }
            ],
            "hosts": [
                {
                    "id": "host",
                    "name": "Host",
                    "networks": ["127.0.0.1/32"],
                    "sender": "host@example.org",
                    "profile": "smtp",
                }
            ],
        }
    )


@pytest.fixture
def text(config):
    return dump(config)
