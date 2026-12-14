"""Absolute entry point for MCP hosts launched outside the checkout."""

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    if len(sys.argv) >= 2 and sys.argv[1] == "mcp":
        import argparse

        from workshop.review import server

        parser = argparse.ArgumentParser(prog="cad")
        server.register(parser.add_subparsers(dest="command", required=True))
        sys.exit(server.run(parser.parse_args(sys.argv[1:])))
    from workshop.__main__ import main

    sys.exit(main())
