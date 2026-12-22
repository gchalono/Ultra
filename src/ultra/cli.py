from __future__ import annotations

import argparse

from .demo import demo_with_temporary_database


def main() -> None:
    parser = argparse.ArgumentParser(prog="ultra")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("demo", help="run deterministic accepted and rejected workflows")
    args = parser.parse_args()
    if args.command == "demo":
        print("Ultra deterministic controller demonstration")
        for line in demo_with_temporary_database():
            print(f"- {line}")


if __name__ == "__main__":
    main()
