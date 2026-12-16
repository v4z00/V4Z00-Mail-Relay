import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.config import Profile
from app.smtp import Tokens, deliver


def m365():
    return Profile(
        id="m365",
        name="Test",
        username="mail@example.org",
        secret_file="/run/secrets/test",
        tenant_id="11111111-1111-1111-1111-111111111111",
        client_id="22222222-2222-2222-2222-222222222222",
    )


def test_m365_uses_msal_application_flow_and_cache(monkeypatch):
    application = MagicMock()
    application.return_value.acquire_token_for_client.return_value = {
        "access_token": "synthetic-token"
    }
    monkeypatch.setattr("msal.ConfidentialClientApplication", application)
    monkeypatch.setattr("app.smtp.read_secret", lambda _: "synthetic-secret")
    tokens = Tokens()
    profile = m365()
    assert tokens.get(profile) == tokens.get(profile) == "synthetic-token"
    assert application.call_count == 1
    assert (
        application.call_args.kwargs["authority"]
        == "https://login.microsoftonline.com/" + profile.tenant_id
    )
    application.return_value.acquire_token_for_client.assert_called_with(
        scopes=["https://outlook.office365.com/.default"]
    )


def test_m365_token_error_never_becomes_an_auth_payload(monkeypatch):
    application = MagicMock()
    application.return_value.acquire_token_for_client.return_value = {
        "error": "invalid_client",
        "error_description": "synthetic-sensitive-detail",
    }
    monkeypatch.setattr("msal.ConfidentialClientApplication", application)
    monkeypatch.setattr("app.smtp.read_secret", lambda _: "synthetic-secret")
    with pytest.raises(RuntimeError, match="OAuth token acquisition failed") as caught:
        Tokens().get(m365())
    assert "sensitive" not in str(caught.value)


def test_google_refresh_uses_fixed_endpoint(monkeypatch):
    credentials = MagicMock()
    credentials.return_value.valid = False
    credentials.return_value.token = "synthetic-google-token"
    monkeypatch.setattr("google.oauth2.credentials.Credentials", credentials)
    monkeypatch.setattr(
        "app.smtp.read_secret",
        lambda _: json.dumps(
            {"client_id": "test", "client_secret": "test", "refresh_token": "test"}
        ),
    )
    profile = Profile(
        id="google",
        name="Google",
        kind="google",
        server="smtp.gmail.com",
        username="mail@example.org",
        secret_file="/run/secrets/google",
    )
    assert Tokens().get(profile) == "synthetic-google-token"
    assert (
        credentials.call_args.kwargs["token_uri"]
        == "https://oauth2.googleapis.com/token"
    )
    credentials.return_value.refresh.assert_called_once()


def test_xoauth2_is_only_sent_after_tls(monkeypatch):
    smtp = MagicMock()
    smtp.sendmail.return_value = {}
    smtp.esmtp_features = {}
    connection = MagicMock()
    connection.return_value.__enter__.return_value = smtp
    monkeypatch.setattr("app.smtp.smtplib.SMTP", connection)
    deliver(
        m365(),
        "relay.example.org",
        "from@example.org",
        "to@example.org",
        b"body",
        SimpleNamespace(get=lambda _: "synthetic-token"),
    )
    assert [call[0] for call in smtp.method_calls] == [
        "ehlo",
        "starttls",
        "ehlo",
        "auth",
        "sendmail",
    ]
    auth = smtp.auth.call_args.args
    assert auth[0] == "XOAUTH2"
    assert auth[1]() == "user=mail@example.org\x01auth=Bearer synthetic-token\x01\x01"
    assert auth[1](b"error") == ""


def test_m365_certificate_uses_native_pem_and_msal(monkeypatch):
    application = MagicMock()
    application.return_value.acquire_token_for_client.return_value = {
        "access_token": "synthetic-token"
    }
    monkeypatch.setattr("msal.ConfidentialClientApplication", application)
    monkeypatch.setattr("app.smtp.read_secret", lambda _: "synthetic-private-pem")
    profile = m365().model_copy(update={"certificate_thumbprint": "a" * 40})
    assert Tokens().get(profile) == "synthetic-token"
    assert application.call_args.kwargs["client_credential"] == {
        "private_key": "synthetic-private-pem",
        "thumbprint": "a" * 40,
    }
