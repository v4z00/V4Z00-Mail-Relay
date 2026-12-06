import pytest
from fastapi.testclient import TestClient
from app.api import create_app

ORIGIN = "http://testserver"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MANAGEMENT_MODE", "standalone")
    for name in ("WEB_READ_ONLY", "REPLICA_URL", "TRUSTED_PROXY_CIDRS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MAILRELAY_STATUS", str(tmp_path / "status"))
    with TestClient(create_app(tmp_path, ORIGIN), headers={"Origin": ORIGIN}) as client:
        yield client


def test_no_internal_user_management(client):
    assert client.get("/api/me").json()["display_name"] == "Netzzugang"
    assert client.get("/api/users").status_code == 404
    assert client.post("/api/login", json={}).status_code == 404
    assert "set-cookie" not in client.get("/").headers
    assert "login-form" not in client.get("/").text


def test_configuration_audit_and_conflict(client, text):
    initial = client.get("/api/config").json()
    payload = {"yaml": text, "revision": initial["draft"]["revision"]}
    saved = client.post("/api/config", json=payload)
    assert saved.status_code == 200
    assert client.post("/api/config", json=payload).status_code == 409
    assert (
        client.post(
            "/api/activate", json={"revision": saved.json()["revision"]}
        ).status_code
        == 503
    )
    history = client.get("/api/history").json()
    assert history[0]["actor"] == "Netzzugang" and history[0]["action"] == "config.save"


def test_csrf_and_html_headers(client):
    assert (
        client.post(
            "/api/config", json={}, headers={"Origin": "https://attacker.example"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/config", content="{}", headers={"Content-Type": "text/plain"}
        ).status_code
        == 403
    )
    assert (
        "frame-ancestors 'none'" in client.get("/").headers["content-security-policy"]
    )
    assert client.get("/").status_code == 200
    assert client.get("/api/revisions/..%2F..%2Fetc%2Fpasswd").status_code in (400, 404)


def test_untrusted_identity_header_is_ignored(client):
    assert (
        client.get("/api/me", headers={"X-Remote-User": "admin"}).json()["display_name"]
        == "Netzzugang"
    )


def test_trusted_proxy_identity_and_parameterized_sql(tmp_path, monkeypatch, text):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "192.0.2.9/32")
    actor = "proxy'; DROP TABLE audit; --"
    with TestClient(
        create_app(tmp_path, ORIGIN),
        client=("192.0.2.9", 5000),
        headers={"Origin": ORIGIN, "X-Remote-User": actor},
    ) as client:
        assert client.get("/api/me").json()["display_name"] == actor
        rev = client.get("/api/config").json()["draft"]["revision"]
        assert (
            client.post("/api/config", json={"yaml": text, "revision": rev}).status_code
            == 200
        )
        assert client.get("/api/history").json()[0]["actor"] == actor


@pytest.mark.parametrize(
    "mode,extra",
    [("ansible", None), ("standalone", "readonly"), ("standalone", "replica")],
)
def test_backend_enforces_readonly(tmp_path, monkeypatch, mode, extra):
    monkeypatch.setenv("MANAGEMENT_MODE", mode)
    monkeypatch.setenv("WEB_READ_ONLY", "true" if extra == "readonly" else "false")
    if extra == "replica":
        monkeypatch.setenv(
            "REPLICA_URL", "https://primary.example.org/api/replica/config"
        )
    else:
        monkeypatch.delenv("REPLICA_URL", raising=False)
    with TestClient(create_app(tmp_path, ORIGIN), headers={"Origin": ORIGIN}) as client:
        assert client.get("/api/config").json()["read_only"]
        for route in ("config", "activate", "validate"):
            assert client.post("/api/" + route, json={}).status_code == 423
