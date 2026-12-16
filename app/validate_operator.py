"""Operator CLI: validate one exact configuration/policy pair before activation.

Both paths are mandatory. A default would silently validate against the policy
that is active already.
"""

import json
import sys
from pathlib import Path

from .config import revision
from .revisions import Pair


def main(arguments):
    if len(arguments) != 2:
        raise SystemExit("Usage: validate_operator CONFIG POLICY")
    try:
        pair = Pair(*(Path(path).read_text() for path in arguments))
    except Exception as err:
        raise SystemExit("Operator configuration rejected") from err
    print(
        json.dumps(
            {
                "pair": pair.id,
                "runtime": revision(pair.runtime),
                "profiles": [profile.id for profile in pair.config.profiles],
            }
        )
    )


if __name__ == "__main__":
    main(sys.argv[1:])
