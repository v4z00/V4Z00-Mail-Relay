"""Operator CLI: validate one exact configuration/policy pair before activation.

Both paths are mandatory. A default would silently validate against the policy
that is active already.
"""

import hashlib
import json
import sys
from pathlib import Path

from .config import revision
from .revisions import Pair


# Credentials may be rotated. These fields decide which account sends the mail.
BINDING = (
    "kind",
    "server",
    "port",
    "security",
    "username",
    "tenant_id",
    "client_id",
    "secret_file",
)


def digest(value):
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def routes(pair):
    """Comparable facts without addresses, hosts or account names."""
    accounts = {account.profile.id: account for account in pair.bindings.accounts}
    return {
        profile.id: {
            "binding": digest([getattr(profile, field) for field in BINDING]),
            "senders": sorted(map(digest, accounts[profile.id].senders)),
            "recipients": sorted(map(digest, accounts[profile.id].recipients)),
        }
        for profile in pair.config.profiles
    }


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
                "default": pair.config.default_profile,
                "routes": routes(pair),
            }
        )
    )


if __name__ == "__main__":
    main(sys.argv[1:])
