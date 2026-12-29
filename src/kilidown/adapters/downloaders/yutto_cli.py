"""Isolated entry point for the pinned yutto 2.3.1 CLI.

The default download ExecutionScope does not pass verify=True to create_client.
Enforce certificate checks and disable ambient login profiles. Keep the
change local to the engine process, never modify installed packages.
"""

from functools import partial
from importlib.metadata import version

from kilidown.adapters.auth import EngineAccess
from kilidown.domain import require


def check_access(access):
    require(isinstance(access, EngineAccess), "VAULT")
    access.require_guest("yutto")


def guest_auth(args):
    # The pinned CLI otherwise looks for a default profile even without --auth-file.
    require(not (args.auth or args.sessdata or args.auth_file), "LOGIN_MEMORY_HANDOFF_UNSUPPORTED")


def main():
    if version("yutto") != "2.3.1":
        raise RuntimeError("Unvalidated yutto release")
    from yutto import validator
    from yutto.core import execution
    from yutto.utils.fetcher import create_client

    validator.hydrate_auth = guest_auth
    execution.create_client = partial(create_client, verify=True)
    from yutto.__main__ import main as run

    run()


if __name__ == "__main__":
    main()
