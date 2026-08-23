"""Cloud control-plane command entry point."""

import argparse
import json
from collections.abc import Sequence

from .application import health


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-cloud")
    parser.add_argument("command", choices=("health",))
    args = parser.parse_args(argv)
    if args.command == "health":
        print(json.dumps(health().model_dump(mode="json"), sort_keys=True))
    return 0
