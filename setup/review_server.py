"""Absolute entry point for MCP hosts launched outside the checkout."""

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from workshop.__main__ import main

    sys.exit(main())
