"""Command line entry point.

    python -m tip sync            extract the last 14 days, rebuild, check
    python -m tip sync --days 365 backfill a year
    python -m tip load            rebuild the warehouse from raw files only
    python -m tip check           run the data-quality checks
    python -m tip status          today's readiness, fitness and week so far
    python -m tip ask "..."       one question to the coach
    python -m tip coach           chat with the coach
    python -m tip eval            score the coach on the eval cases
    python -m tip serve           run the web app on this computer only
    python -m tip lifts           next lifting targets (--undo ID removes an entry)
"""

import argparse
import sys

from tip import checks, load, refresh, report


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


def _offer_notes(proposed: list[str]) -> None:
    """The coach only proposes notes; the athlete decides here."""
    from tip import notes

    for note in proposed:
        print(f"  The coach suggests a note:\n    {note}")
        if not sys.stdin.isatty():
            print("  (not saved: no terminal to confirm in)\n")
            continue
        try:
            keep = input("  Save it to your coach notes? [y/N] ").strip().lower() == "y"
        except (EOFError, KeyboardInterrupt):
            keep = False
        if keep:
            notes.add(note)
            print("  Saved. The coach uses it from the next conversation.\n")
        else:
            print("  Not saved.\n")


def _coach(question: str | None, show_queries: bool) -> int:
    import anthropic

    from tip import coach as coach_module

    try:
        coach = coach_module.Coach()
    except anthropic.AnthropicError as exc:
        print(f"Could not start the coach: {exc}")
        return 1

    def answer(text: str) -> bool:
        print(f"  {refresh.refresh_if_stale()}")
        try:
            reply = coach.ask(text)
        except anthropic.AnthropicError as exc:
            print(coach_module.explain_api_error(exc))
            return False
        _print_reply(reply, show_queries)
        for entry in reply.logged_lifts:
            print(f"  Logged for {entry['date']}: {entry['summary']}")
            print(f"    (undo: python -m tip lifts --undo {entry['id']})\n")
        _offer_notes(reply.proposed_notes)
        return True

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


def _lifts(undo_id: str | None) -> int:
    from tip import lifts

    if undo_id:
        ok = lifts.undo(undo_id)
        print("Removed." if ok else "No entry with that id.")
        return 0 if ok else 1
    result = lifts.targets()
    if not result["exercises"]:
        print("No lifts logged yet. Tell the coach what you lifted.")
        return 0
    print(f"Next targets{' (deload week)' if result['deload_week'] else ''}:")
    for e in result["exercises"]:
        nxt = e["next"]
        line = f"  {e['name']}: top {nxt['top_set']['weight_lb']:g} x {nxt['top_set']['reps']}"
        if nxt["backoff_set"]:
            line += f", back-off {nxt['backoff_set']['weight_lb']:g} x {nxt['backoff_set']['reps']}"
        print(f"{line}  ({nxt['why']})")
    return 0


def _serve(port: int) -> int:
    """Local development: no sign-in, so it only listens on this computer."""
    import os

    import uvicorn

    os.environ["TIP_DEV"] = "1"
    os.environ.setdefault("PUBLIC_URL", f"http://127.0.0.1:{port}")
    uvicorn.run("tip.web.app:create_app", factory=True, host="127.0.0.1", port=port)
    return 0


def _eval(args) -> int:
    from tip import eval_run, evaluate

    flow = eval_run.flow_dir_for(args.data)
    if args.snapshot:
        print(f"Snapshot saved: {evaluate.take_snapshot()}")
        return 0
    if args.review:
        print(f"Review sheet: {evaluate.write_review(flow / 'cases-review.md', args.data)}")
        return 0
    if args.approve_harness:
        print(f"Harness approved ({eval_run.approve_harness(flow)[:12]}).")
        return 0
    if args.regrade:
        return eval_run.regrade(args.variant, args.data, args.workers)
    return eval_run.run_eval(
        args.variant, args.reps, args.data, args.only, args.workers, args.timeout_s
    )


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

    lft = sub.add_parser("lifts", help="next lifting targets")
    lft.add_argument("--undo", metavar="ID", help="remove a logged entry")

    srv = sub.add_parser("serve", help="run the web app on this computer only")
    srv.add_argument("--port", type=int, default=8080)

    ev = sub.add_parser("eval", help="score the coach on the eval cases")
    ev.add_argument("--variant", default="baseline")
    ev.add_argument("--reps", type=int, default=2)
    ev.add_argument("--data", choices=["snapshot", "live"], default="snapshot")
    ev.add_argument("--only", nargs="*", help="case ids to run")
    ev.add_argument("--workers", type=int, default=4)
    ev.add_argument("--timeout-s", type=int, default=240)
    ev.add_argument("--snapshot", action="store_true", help="freeze the current warehouse")
    ev.add_argument("--review", action="store_true", help="write the case review sheet")
    ev.add_argument("--approve-harness", action="store_true")
    ev.add_argument("--regrade", action="store_true", help="grade stored answers again")

    args = parser.parse_args()

    if args.command == "status":
        report.run()
        return 0
    if args.command == "lifts":
        return _lifts(args.undo)
    if args.command == "serve":
        return _serve(args.port)
    if args.command == "eval":
        return _eval(args)
    if args.command == "ask":
        return _coach(args.question, args.show_queries)
    if args.command == "coach":
        return _coach(None, args.show_queries)
    if args.command == "sync":
        return 0 if refresh.sync(args.days) else 1
    if args.command == "load":
        load.run()
    return 0 if checks.run() else 1


if __name__ == "__main__":
    sys.exit(main())
