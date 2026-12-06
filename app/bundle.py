"""Fixed-layout split YAML. No arbitrary include paths or executable tags."""

from pathlib import Path

import yaml

from .config import Config, dump, parse, load_document
from .store import atomic_write


def export_bundle(config: Config, folder: Path):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    core = {
        "schema_version": config.schema_version,
        "hostname": config.hostname,
        "default_profile": config.default_profile,
    }
    atomic_write(folder / "relay.yml", yaml.safe_dump(core, sort_keys=False))
    atomic_write(
        folder / "hosts.yml",
        yaml.safe_dump(
            [h.model_dump() for h in config.hosts], sort_keys=False, allow_unicode=True
        ),
    )
    profiles = folder / "profiles"
    profiles.mkdir(exist_ok=True)
    for profile in config.profiles:
        atomic_write(
            profiles / f"{profile.id}.yml",
            yaml.safe_dump(profile.model_dump(), sort_keys=False, allow_unicode=True),
        )


def compile_bundle(folder: Path) -> Config:
    folder = Path(folder)

    def load(path):
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 131072:
            raise ValueError("Invalid bundle file")
        return load_document(path.read_text())

    if folder.is_symlink() or (folder / "profiles").is_symlink():
        raise ValueError("Symlinks are not allowed")
    core = load(folder / "relay.yml")
    if not isinstance(core, dict) or set(core) != {
        "schema_version",
        "hostname",
        "default_profile",
    }:
        raise ValueError(
            "relay.yml must contain schema_version, hostname and default_profile"
        )
    files = sorted((folder / "profiles").glob("*.yml"))
    if not 1 <= len(files) <= 50:
        raise ValueError("Bundle requires 1–50 profiles")
    profiles = []
    for path in files:
        value = load(path)
        if not isinstance(value, dict) or value.get("id") != path.stem:
            raise ValueError("Profile filename must match its id")
        profiles.append(value)
    config = Config.model_validate(
        {**core, "hosts": load(folder / "hosts.yml"), "profiles": profiles}
    )
    # Apply the same size and complexity bounds as the single-file representation.
    return parse(dump(config))
