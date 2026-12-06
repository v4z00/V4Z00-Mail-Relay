import pytest
from app.config import Config, dump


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
