from pathlib import Path
import re

from fastapi.testclient import TestClient

from app.api import create_app


def test_readmes_link_each_other_and_contain_the_four_binding_rules():
    for name, other in [("README.md", "README.de.md"), ("README.de.md", "README.md")]:
        text = Path(name).read_text()
        assert f"]({other})" in text
        assert re.findall(r"^([1-4])\. \*\*", text, re.MULTILINE) == [
            "1",
            "2",
            "3",
            "4",
        ]
        for required in (
            "ansible-ui",
            "ansible-runner",
            "0600",
            "no_log",
            "Application SMTP.SendAsApp",
        ):
            assert required in text
        assert "tests/i18n.test.cjs" in text


def test_api_errors_are_language_neutral_and_do_not_echo_input(tmp_path):
    with TestClient(
        create_app(tmp_path, "http://testserver"),
        headers={"Origin": "http://testserver"},
    ) as client:
        for language in ("en", "de"):
            response = client.post(
                "/api/validate",
                json={"yaml": "password: synthetic-canary-must-not-echo"},
                headers={"Accept-Language": language},
            )
            assert response.status_code == 400
            assert response.json() == {
                "error": "validation_failed",
                "error_code": "validation_failed",
            }
            assert "synthetic-canary" not in response.text
        response = client.post("/api/activate", json={"revision": "ignored"})
        assert response.status_code == 503
        assert response.json()["error_code"] == "activation_blocked"
