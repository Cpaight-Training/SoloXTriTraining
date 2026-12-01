"""Command line entry point.

    python -m tip sync            extract the last 14 days, rebuild, check
    python -m tip sync --days 365 backfill a year
    python -m tip load            rebuild the warehouse from raw files only
    python -m tip check           run the data-quality checks
    python -m tip status          today's readiness, fitness and week so far
    python -m tip ask "..."       one question to the coach
    python -m tip coach           chat with the coach
"""

import argparse
import sys

from tip import checks, extract, load, report


def _print_reply(reply, show_queries: bool) -> None:
    if show_queries:
        for call in reply.tool_calls:
            detail = " ".join(str(call["input"].get("query", "")).split())
            print(f"  [{call['name']}] {detail}".rstrip())
    print(f"\n{reply.text}\n")
    print(
        f"  ({len(reply.tool_calls)} lookups, "
        f"{reply.input_tokens + reply.cache_read_tokens + reply.cache_write_tokens:,} tokens in, "
        f"{reply.output_tokens:,} out, about ${reply.cost_usd:.3f})\n"
    )


def _coach(question: str | None, show_queries: bool) -> int:
    import anthropic

    from tip import coach as coach_module

    try:
        coach = coach_module.Coach()
    except anthropic.AnthropicError as exc:
        print(f"Could not start the coach: {exc}")
        return 1

    def answer(text: str) -> bool:
        try:
            _print_reply(coach.ask(text), show_queries)
            return True
        except anthropic.AnthropicError as exc:
            print(coach_module.explain_api_error(exc))
            return False

    if question is not None:
        return 0 if answer(question) else 1

    print("Coach ready. Ask a question, or press Enter on an empty line to leave.\n")
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text or text.lower() in ("exit", "quit"):
            break
        answer(text)
    return 0


def main() -> int:
    # Coach replies can contain characters the default Windows console
    # encoding cannot print.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(prog="tip")
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync", help="extract from Garmin, rebuild, check")
    sync.add_argument("--days", type=int, default=14)
    sub.add_parser("load", help="rebuild the warehouse from raw files")
    sub.add_parser("check", help="run data-quality checks")
    sub.add_parser("status", help="today's readiness, fitness and week so far")
    ask = sub.add_parser("ask", help="one question to the coach")
    ask.add_argument("question")
    ask.add_argument("--show-queries", action="store_true")
    chat = sub.add_parser("coach", help="chat with the coach")
    chat.add_argument("--show-queries", action="store_true")

    args = parser.parse_args()

    if args.command == "status":
        report.run()
        return 0
    if args.command == "ask":
        return _coach(args.question, args.show_queries)
    if args.command == "coach":
        return _coach(None, args.show_queries)
    if args.command == "sync":
        extract.run(args.days)
    if args.command in ("sync", "load"):
        load.run()
    return 0 if checks.run() else 1


if __name__ == "__main__":
    sys.exit(main())
