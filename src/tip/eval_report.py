"""Readable outputs from an eval run. Nothing here affects a score."""

import json
from pathlib import Path


def _fence(text: str) -> str:
    ticks = "```"
    while ticks in text:
        ticks += "`"
    return f"{ticks}\n{text.strip()}\n{ticks}"


def load_rows(variant_dir: Path) -> list[dict]:
    path = variant_dir / "results.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def write_graded_sheet(variant_dir: Path, only_failures: bool = False) -> Path:
    """Every answer next to its grade and the grader's reasoning, as markdown."""
    rows = sorted(load_rows(variant_dir), key=lambda r: (r["grade"]["correct"], r["prompt_id"], r["rep"]))
    if only_failures:
        rows = [r for r in rows if not r["grade"]["correct"]]
    passed = sum(r["grade"]["correct"] for r in rows)
    lines = [
        f"# Coach eval: graded answers ({variant_dir.name})",
        "",
        f"{len(rows)} answers, {passed} passed. Failures are listed first.",
        "",
        "| result | case | run | graded by | words | seconds |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        result = "pass" if r["grade"]["correct"] else "**FAIL**"
        by = "judge model" if r.get("judge_model") else "code"
        lines.append(
            f"| {result} | {r['prompt_id']} | {r['rep'] + 1} | {by} | {r['words']} | {r['latency_s']} |"
        )
    for r in rows:
        result = "PASS" if r["grade"]["correct"] else "FAIL"
        lines += ["", f"## {result}: {r['prompt_id']} (run {r['rep'] + 1})", "", "Question:", ""]
        lines += [_fence(r["prompt"]), "", "The coach's answer:", "", _fence(r["meta"]["answer"]), ""]
        lines.append("How it was graded:")
        lines.append("")
        if r.get("judge_model"):
            for check, verdict in zip(r["meta"].get("checks", []), r["explanation"]["correct"].split(" | ")):
                lines += [f"- Check: {check}", f"  - Judge: {verdict}"]
        else:
            lines += [f"- {part}" for part in r["explanation"]["correct"].split("; ")]
    out = variant_dir.parent / f"graded-{variant_dir.name}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out
