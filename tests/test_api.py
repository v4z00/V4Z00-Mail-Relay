import pytest
from fastapi.testclient import TestClient
from app.api import ADMIN_HEADER, create_app

ORIGIN = "https://testserver"


@pytest.fixture
def client(tmp_path, monkeypatch, admin_token):
    monkeypatch.setenv("MANAGEMENT_MODE", "standalone")
    for name in ("WEB_READ_ONLY", "REPLICA_URL", "TRUSTED_PROXY_CIDRS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MAILRELAY_STATUS", str(tmp_path / "status"))
    with TestClient(
        create_app(tmp_path, ORIGIN), headers={**admin_token, "Origin": ORIGIN}
    ) as client:
        yield client


def test_no_internal_user_management(client):
    assert client.get("/api/me").json() == {
        "display_name": "admin",
        "attributed": False,
        "access": "admin-token",
    }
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
    assert history[0]["actor"] == "admin" and history[0]["action"] == "config.save"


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
        == "admin"
    )


def test_trusted_proxy_identity_and_parameterized_sql(
    tmp_path, monkeypatch, text, admin_token
):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "192.0.2.9/32")
    actor = "proxy'; DROP TABLE audit; --"
    with TestClient(
        create_app(tmp_path, ORIGIN),
        client=("192.0.2.9", 5000),
        headers={**admin_token, "Origin": ORIGIN, "X-Remote-User": actor},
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
def test_backend_enforces_readonly(tmp_path, monkeypatch, mode, extra, admin_token):
    monkeypatch.setenv("MANAGEMENT_MODE", mode)
    monkeypatch.setenv("WEB_READ_ONLY", "true" if extra == "readonly" else "false")
    if extra == "replica":
        monkeypatch.setenv(
            "REPLICA_URL", "https://primary.example.org/api/replica/config"
        )
    else:
        monkeypatch.delenv("REPLICA_URL", raising=False)
    with TestClient(
        create_app(tmp_path, ORIGIN), headers={**admin_token, "Origin": ORIGIN}
    ) as client:
        assert client.get("/api/config").json()["read_only"]
        for route in ("config", "activate", "validate"):
            assert client.post("/api/" + route, json={}).status_code == 423


@pytest.mark.parametrize("peer", ["127.0.0.1", "192.0.2.9"])
def test_all_admin_reads_and_writes_reject_proxy_identity_without_token(
    tmp_path, monkeypatch, admin_token, text, peer
):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "192.0.2.9/32")
    app = create_app(tmp_path, ORIGIN)
    baseline = app.state.store.read()
    with TestClient(
        app,
        client=(peer, 5000),
        headers={"Origin": ORIGIN, "X-Remote-User": "Proxy Admin"},
    ) as client:
        for path in (
            "me",
            "config",
            "bundle",
            "history",
            "revisions/" + "a" * 64,
            "status",
            "accounts/smtp",
        ):
            result = client.get("/api/" + path)
            assert result.status_code == 401
            assert result.json()["error_code"] == "admin_auth_required"
            assert result.headers["cache-control"] == "no-store"
        for path in ("validate", "config", "activate", "accounts"):
            assert (
                client.post(
                    "/api/" + path,
                    json={"yaml": text, "revision": baseline["revision"]},
                ).status_code
                == 401
            )
        assert client.head("/api/config").status_code == 401
        assert client.get("/%61pi/config").status_code == 401
        assert (
            client.get("/api/config", headers={ADMIN_HEADER: "bad"}).status_code == 401
        )
        assert (
            client.get("/api/config", headers=list(admin_token.items()) * 2).status_code
            == 401
        )
        assert (
            client.get(
                "/api/config", params={"token": admin_token[ADMIN_HEADER]}
            ).status_code
            == 401
        )
        assert client.get("/").status_code == 200
        assert client.get("/static/app.js").status_code == 200
        assert client.get("/health").json() == {"ok": True}
        assert client.get("/api/config", headers=admin_token).status_code == 200
    assert app.state.store.read() == baseline
    assert not app.state.audit.history()


@pytest.mark.parametrize(
    "problem", ["missing", "malformed", "wide_mode", "symlink", "directory"]
)
def test_missing_or_unusable_token_fails_closed_in_readonly_mode(
    tmp_path, monkeypatch, admin_token, problem
):
    monkeypatch.setenv("MANAGEMENT_MODE", "ansible")
    path = tmp_path / "admin_token"
    if problem == "missing":
        path.unlink()
    elif problem == "malformed":
        path.write_text("invalid\n")
    elif problem == "wide_mode":
        path.chmod(0o644)
    elif problem == "symlink":
        path.rename(path.with_suffix(".original"))
        path.symlink_to(path.with_suffix(".original"))
    elif problem == "directory":
        path.unlink()
        path.mkdir()
    with TestClient(create_app(tmp_path, ORIGIN), headers=admin_token) as client:
        assert client.get("/health").status_code == 200
        result = client.get("/api/config")
        assert result.status_code == 503
        assert result.json()["error_code"] == "admin_auth_unavailable"
        assert client.post("/api/config", json={}).status_code == 503


def test_token_rotation_applies_without_restart(tmp_path, admin_token):
    path = tmp_path / "admin_token"
    replacement = path.with_suffix(".next")
    replacement.touch(mode=0o600)
    next_token = "ab" * 32
    replacement.write_text(next_token)
    with TestClient(create_app(tmp_path, ORIGIN)) as client:
        assert client.get("/api/me", headers=admin_token).status_code == 200
        replacement.replace(path)
        assert client.get("/api/me", headers=admin_token).status_code == 401
        assert (
            client.get("/api/me", headers={ADMIN_HEADER: next_token}).status_code == 200
        )
