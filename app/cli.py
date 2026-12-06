import argparse
from pathlib import Path

from .config import dump, parse


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate")
    validate.add_argument("path", type=Path)
    sub.add_parser(
        "init-env",
        help="Initialize once from SMTP_* variables without overwriting YAML",
    )
    split = sub.add_parser("split-config", help="Export fixed-layout YAML files")
    split.add_argument("source", type=Path)
    split.add_argument("destination", type=Path)
    compile_cmd = sub.add_parser(
        "compile-config", help="Validate split YAML and atomically compile runtime YAML"
    )
    compile_cmd.add_argument("source", type=Path)
    compile_cmd.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.command == "validate":
        parse(args.path.read_text())
        print("Configuration valid")
    elif args.command == "split-config":
        from .bundle import export_bundle

        if args.destination.exists():
            raise SystemExit(
                "Use a new destination directory to avoid stale profile files"
            )
        export_bundle(parse(args.source.read_text()), args.destination)
        print("Split configuration exported; no secrets included")
    elif args.command == "compile-config":
        from .bundle import compile_bundle
        from .store import atomic_write

        config = compile_bundle(args.source)
        atomic_write(args.destination, dump(config))
        print("Configuration validated and compiled")
    elif args.command == "init-env":
        raise SystemExit(
            "Use the operator-only docker/bootstrap-example.sh; UI storage cannot activate runtime configuration"
        )


if __name__ == "__main__":
    main()
