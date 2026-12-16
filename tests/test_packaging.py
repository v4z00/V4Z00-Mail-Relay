import runpy
import subprocess
from pathlib import Path

import pytest
import yaml


def test_compose_tmpfs_entries_are_whole_mount_strings():
    data = yaml.safe_load(Path("compose.yml").read_text())
    for service in data["services"].values():
        for mount in service.get("tmpfs", []):
            assert isinstance(mount, str) and mount.startswith("/")
    assert data["services"]["web"]["tmpfs"] == ["/tmp:rw,noexec,nosuid,size=16m"]


def test_web_is_optional_and_no_docker_socket_or_user_management_is_packaged():
    text = Path("compose.yml").read_text()
    data = yaml.safe_load(text)
    assert data["services"]["web"]["profiles"] == ["web"]
    assert "docker.sock" not in text
    assert not Path("app/accounts.py").exists()
    assert "login-form" not in Path("app/static/index.html").read_text()


def test_both_dockerfile_contexts_exclude_private_runtime_files():
    main = Path("Dockerfile.dockerignore").read_text()
    assert Path("docker/keepalived.Dockerfile.dockerignore").read_text() == main
    assert {
        "secrets",
        "data",
        "runtime",
        "policy",
        ".env",
        "ARBEITSSTAND.md",
        "**/managed",
        "**/secrets",
        "**/.plan-key",
        "**/keepalived.conf*",
        "!examples/keepalived.conf",
        "!ansible/roles/mailrelay_server/templates/keepalived.conf.j2",
    } <= set(main.splitlines())


@pytest.mark.parametrize(
    "private",
    (
        "managed/active.yml",
        "nested/managed/pending.yml",
        "keepalived.conf",
        "nested/keepalived.conf.20261215~",
        "export/.plan-key",
        "export/backups/20261215/secrets/migrated_smtp_password",
    ),
)
def test_generated_paths_are_excluded_even_if_added_to_public_allowlist(
    private, monkeypatch
):
    tracked_sources = [
        "examples/keepalived.conf",
        "ansible/roles/mailrelay_server/templates/keepalived.conf.j2",
    ]
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin"],
        input="\n".join([private, *tracked_sources]) + "\n",
        text=True,
        check=True,
        capture_output=True,
    )
    assert ignored.stdout.splitlines() == [private]
    hook = runpy.run_path(".githooks/staging_manifest.py")
    public = ["PUBLIC_FILES.txt", *tracked_sources]

    def fake_git(*args):
        if args == ("ls-files", "--stage", "-z"):
            return "".join(f"100644 oid 0\t{path}\0" for path in public).encode()
        assert args == ("cat-file", "blob", "oid")
        return "\n".join(public).encode()

    entries = hook["entries"]
    monkeypatch.setitem(entries.__globals__, "git", fake_git)
    assert set(entries(":index")) == set(public)
    public.append(private)
    with pytest.raises(ValueError, match="Private path"):
        entries(":index")


def test_compose_mappings_have_no_duplicate_keys():
    from yaml.nodes import MappingNode, SequenceNode

    def validate(node):
        if isinstance(node, MappingNode):
            keys = [key.value for key, _ in node.value]
            assert len(keys) == len(set(keys)), (
                f"Duplicate key at line {node.start_mark.line + 1}"
            )
            for _, value in node.value:
                validate(value)
        elif isinstance(node, SequenceNode):
            for child in node.value:
                validate(child)

    for filename in ("compose.yml", "compose.hostdata.yml", "compose.macvlan.yml"):
        validate(yaml.compose(Path(filename).read_text()))


def test_security_options_are_quoted_whole_strings():
    for filename in ("compose.yml", "compose.macvlan.yml"):
        text = Path(filename).read_text()
        assert text.count("security_opt:") == text.count(
            'security_opt: ["no-new-privileges:true"]'
        )


def test_workflow_expressions_are_not_escaped():
    text = Path(".github/workflows/ci.yml").read_text()
    assert "\\$" not in text
    job = yaml.safe_load(text)["jobs"]["checks"]
    assert job["name"] == "${{ matrix.name }}"
    assert job["container"] == "${{ matrix.container }}"
    assert [entry["container"] for entry in job["strategy"]["matrix"]["include"]] == [
        "",
        "debian:12",
        "debian:13",
    ]


def test_postfix_limit_leaves_room_for_headers_and_queue_records():
    from app.smtp import MAX_EGRESS, MAX_HANDOFF, MAX_MESSAGE

    line = next(
        line
        for line in Path("docker/main.cf").read_text().splitlines()
        if line.startswith("message_size_limit")
    )
    postfix = int(line.split("=")[1])
    assert MAX_MESSAGE < MAX_HANDOFF <= postfix - 512 * 1024
    # Every line can consist of one stuffed dot: three bytes become four.
    assert MAX_EGRESS >= postfix * 4 // 3
