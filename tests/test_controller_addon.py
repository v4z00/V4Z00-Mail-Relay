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


def test_bilingual_addon_help_hashes_match_source():
    import hashlib

    text = Path("integration/mail-relay.md").read_text()
    meta = json.loads(text.split("```json\n")[1].split("```")[0])
    assert set(meta["i18n"]) == {"en", "de"}
    for name, digest in meta["source_hashes"].items():
        source = name.replace("playbooks/services/mailrelay/", "").replace(
            "bin/control.d/", "integration/"
        )
        assert hashlib.sha256(Path(source).read_bytes()).hexdigest() == digest
