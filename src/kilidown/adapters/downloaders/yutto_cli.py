"""Isolated entry point for the pinned yutto 2.3.1 CLI.

The default download ExecutionScope does not pass verify=True to create_client.
Enforce certificate checks before any authenticated network access. Keep the
change local to the engine process, never modify installed packages.
"""

from functools import partial
from importlib.metadata import version

from yutto.core import execution
from yutto.utils.fetcher import create_client


def main():
    if version("yutto") != "2.3.1":
        raise RuntimeError("Unvalidated yutto release")
    execution.create_client = partial(create_client, verify=True)
    from yutto.__main__ import main as run

    run()


if __name__ == "__main__":
    main()
