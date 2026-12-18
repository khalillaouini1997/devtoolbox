"""PyInstaller entry point for packaged builds (Windows/Linux)."""
import sys

from devtoolbox.webapp import main

if __name__ == "__main__":
    sys.exit(main())
