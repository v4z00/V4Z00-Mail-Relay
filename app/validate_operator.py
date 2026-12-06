"""Operator CLI: fixed schema + immutable account policy validation."""

import sys
from pathlib import Path
from .config import parse
from .bindings import read_bindings

if __name__ == "__main__":
    try:
        read_bindings().check(parse(Path(sys.argv[1]).read_text()))
    except Exception as err:
        raise SystemExit("Operator configuration rejected") from err
    print("Operator configuration valid")
