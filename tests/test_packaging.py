from pathlib import Path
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
    assert {"secrets", "data", "runtime", "policy", ".env", "ARBEITSSTAND.md"} <= set(
        main.splitlines()
    )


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
