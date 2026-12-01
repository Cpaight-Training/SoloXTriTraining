"""Command line entry point.

    python -m tip sync            extract the last 14 days, rebuild, check
    python -m tip sync --days 365 backfill a year
    python -m tip load            rebuild the warehouse from raw files only
    python -m tip check           run the data-quality checks
    python -m tip status          today's readiness, fitness and week so far
"""

import argparse
import sys

from tip import checks, extract, load, report


def main() -> int:
    parser = argparse.ArgumentParser(prog="tip")
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync", help="extract from Garmin, rebuild, check")
    sync.add_argument("--days", type=int, default=14)
    sub.add_parser("load", help="rebuild the warehouse from raw files")
    sub.add_parser("check", help="run data-quality checks")
    sub.add_parser("status", help="today's readiness, fitness and week so far")

    args = parser.parse_args()

    if args.command == "status":
        report.run()
        return 0
    if args.command == "sync":
        extract.run(args.days)
    if args.command in ("sync", "load"):
        load.run()
    return 0 if checks.run() else 1


if __name__ == "__main__":
    sys.exit(main())
