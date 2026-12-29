"""PyInstaller console entry point for the desktop backend and stdio roles."""

from kilidown.core.roles import main

if __name__ == "__main__":
    raise SystemExit(main())
