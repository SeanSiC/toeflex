"""Processing Node command entry point."""

import argparse
import json
from collections.abc import Sequence

from .capability import capability_manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-processing-node")
    parser.add_argument("command", choices=("health",))
    args = parser.parse_args(argv)
    if args.command == "health":
        print(json.dumps(capability_manifest(), sort_keys=True))
    return 0
