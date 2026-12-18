import hashlib
import json
import os
from pathlib import Path
import subprocess


def test_controller_addon_has_dedicated_paths_and_no_automatic_deployment(tmp_path):
    meta = json.loads(Path("controller-addon.json").read_text())
    assert (
        meta["name"] == "MailRelay"
        and meta["mount_prefix"] == "playbooks/services/mailrelay"
    )
    assert meta["replaces"] == [] and meta["authentication"] == "anonymous"
    env = {**os.environ, "CONTROL_PROJECT_ROOT": str(tmp_path)}
    result = subprocess.run(
        ["bash", "integration/mail-relay.sh", "--help"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0 and "WORK IN PROGRESS" in result.stdout
    assert (
        subprocess.run(
            ["bash", "integration/mail-relay.sh", "--deploy"],
            env=env,
            capture_output=True,
        ).returncode
        == 2
    )
    assert (
        subprocess.run(
            ["bash", "integration/mail-relay.sh", "--path", "arbitrary"],
            env=env,
            capture_output=True,
        ).returncode
        == 2
    )
    assert not list(tmp_path.iterdir())


def test_bilingual_addon_help_matches_controller_contract():
    addon = json.loads(Path("controller-addon.json").read_text())
    exports = {target: source for source, target in addon["exports"].items()}
    page = "descriptions/commands/mail-relay.md"
    text = Path(exports[page]).read_text()
    help_meta = json.loads(text.split("```json\n")[1].split("```")[0])
    assert set(help_meta["i18n"]) == {"en", "de"}
    for translation in help_meta["i18n"].values():
        assert translation["title"].strip() and translation["description"].strip()
    assert help_meta["title"] == help_meta["i18n"]["de"]["title"]
    assert (
        help_meta["i18n"]["en"]["title"]
        == "Inspect the V4Z00 Mail Relay development add-on"
    )
    assert help_meta["ref"] == Path(page).stem
    registry_path = "bin/control.d/mail-relay.json"
    (command,) = json.loads(Path(exports[registry_path]).read_text())["commands"]
    assert command["name"] == help_meta["ref"]
    assert sorted(help_meta["sources"]) == sorted(
        [registry_path, command["handler"], *command["requires"]]
    )
    assert help_meta["source_hashes"].keys() == set(help_meta["sources"])
    for target, digest in help_meta["source_hashes"].items():
        if target in exports:
            source = exports[target]
        else:
            source = str(Path(target).relative_to(addon["mount_prefix"]))
            assert source in addon["payload"] or any(
                item.endswith("/") and source.startswith(item)
                for item in addon["payload"]
            )
        assert hashlib.sha256(Path(source).read_bytes()).hexdigest() == digest, target


def test_registry_helpers_are_public_but_outside_the_controller_payload():
    addon = json.loads(Path("controller-addon.json").read_text())
    public = set(Path("PUBLIC_FILES.txt").read_text().splitlines())
    for path in ("env.example", "ci/publish-ghcr.sh"):
        assert path in public and Path(path).is_file()
        assert path not in addon["exports"]
        assert not any(
            path == entry or (entry.endswith("/") and path.startswith(entry))
            for entry in addon["payload"]
        )
    assert not {".env.example", ".github/scripts/publish-ghcr.sh"} & public
