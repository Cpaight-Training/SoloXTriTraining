"""Eval for the coach: cases, snapshots, and the review sheet.

Cases live in evals/coach_cases.toml. Nothing in a case is a hand-typed
answer: reference SQL computes the expected values (or the facts a judge is
given) from whichever warehouse the eval runs against.

Snapshots are frozen copies of the warehouse and the private coach notes,
kept under data/snapshots/<date>/ (git-ignored). Each case names the snapshot
it runs on (the case file sets a default), so adding a snapshot for new
cases never changes the data older cases are graded against. Running against
a snapshot keeps scores comparable from run to run; running against the live
warehouse is a sanity check.
"""

import shutil
import tomllib
from datetime import date, datetime
from pathlib import Path


from tip.config import DATA_DIR, DB_PATH, REPO_ROOT
from tip.db import connect_read_only

CASES_PATH = REPO_ROOT / "evals" / "coach_cases.toml"
SNAPSHOT_DIR = DATA_DIR / "snapshots"
EVAL_DIR = DATA_DIR / "eval" / "coach"
NOTES_NAME = "coach_notes.md"


# ---------- snapshots ----------


def take_snapshot() -> Path:
    """Freeze the current warehouse and coach notes under today's data date."""
    with connect_read_only(DB_PATH) as con:
        as_of = con.execute("select max(date) from calendar").fetchone()[0]
    target = SNAPSHOT_DIR / as_of.isoformat()
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(DB_PATH, target / "warehouse.duckdb")
    notes = DATA_DIR / NOTES_NAME
    if notes.exists():
        shutil.copy2(notes, target / NOTES_NAME)
    return target


def snapshot_path(name: str) -> Path:
    path = SNAPSHOT_DIR / name
    if not (path / "warehouse.duckdb").exists():
        raise SystemExit(f"Snapshot {name} is missing from {SNAPSHOT_DIR}.")
    return path


def source_for(case: dict, data: str) -> tuple[Path, Path]:
    """The warehouse and coach notes a case runs against."""
    if data == "live":
        return DB_PATH, DATA_DIR / NOTES_NAME
    snapshot = snapshot_path(case["snapshot"])
    return snapshot / "warehouse.duckdb", snapshot / NOTES_NAME


# ---------- cases ----------


def load_cases() -> list[dict]:
    with CASES_PATH.open("rb") as f:
        doc = tomllib.load(f)
    cases = doc["case"]
    ids = [c["id"] for c in cases]
    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        raise ValueError(f"Duplicate case ids: {sorted(duplicates)}")
    for case in cases:
        case.setdefault("snapshot", doc.get("snapshot"))
        if not case["snapshot"]:
            raise ValueError(f"{case['id']}: no snapshot named, and the case file sets no default")
        if case["grader"] == "numbers" and not (case.get("sql") and case.get("expect")):
            raise ValueError(f"{case['id']}: a numbers case needs sql and expect")
        if case["grader"] == "judge" and not case.get("checks"):
            raise ValueError(f"{case['id']}: a judge case needs checks")
    return cases


def _plain(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if hasattr(value, "__float__") and not isinstance(value, (int, float, bool)):
        return float(value)  # Decimal
    return value


def _query(con, sql: str) -> list[dict]:
    cur = con.execute(sql)
    columns = [d[0] for d in cur.description]
    return [dict(zip(columns, (_plain(v) for v in row))) for row in cur.fetchall()]


def resolve(case: dict, db_path: Path) -> dict:
    """Compute a case's ground truth from the given warehouse.

    Returns {"expected": [...]} for a numbers case (one entry per expectation,
    with its value filled in) or {"facts": {name: rows}} for a judge case.
    """
    with connect_read_only(db_path) as con:
        if case["grader"] == "numbers":
            rows = _query(con, case["sql"])
            if len(rows) != 1:
                raise ValueError(f"{case['id']}: reference SQL returned {len(rows)} rows, need 1")
            expected = []
            for spec in case["expect"]:
                value = rows[0][spec["column"]]
                if value is None:
                    raise ValueError(f"{case['id']}: expected value {spec['column']} is null")
                expected.append({**spec, "value": value})
            return {"expected": expected}
        return {
            "facts": {name: _query(con, sql) for name, sql in case.get("facts", {}).items()}
        }


# ---------- review sheet ----------


def _fence(text: str) -> str:
    ticks = "```"
    while ticks in text:
        ticks += "`"
    return f"{ticks}\n{text.strip()}\n{ticks}"


def _describe_expected(spec: dict) -> str:
    kind = spec.get("kind", "number")
    if kind == "number":
        tol = spec.get("tol", 0)
        slack = f" (within {tol})" if tol else " (exactly)"
        return f"`{spec['value']}`{slack}"
    return f"`{spec['value']}` ({kind})"


def write_review(out_path: Path, data: str = "snapshot") -> Path:
    cases = load_cases()
    where = "the live warehouse" if data == "live" else "each case's snapshot"
    lines = [
        "# Coach eval: cases for review",
        "",
        f"Ground truth computed from {where}.",
        "",
        "| # | id | type | data | graded by | question |",
        "|---|---|---|---|---|---|",
    ]
    for n, case in enumerate(cases, 1):
        by = "code" if case["grader"] == "numbers" else "judge model"
        on = "live" if data == "live" else case["snapshot"]
        lines.append(f"| {n} | {case['id']} | {case['tags'][0]} | {on} | {by} | {case['question']} |")
    for n, case in enumerate(cases, 1):
        truth = resolve(case, source_for(case, data)[0])
        lines += ["", f"## {n}. {case['id']}", "", "Question:", "", _fence(case["question"]), ""]
        if case["grader"] == "numbers":
            lines.append("Passes if the answer contains every one of these:")
            lines.append("")
            lines += [f"- {s['column']}: {_describe_expected(s)}" for s in truth["expected"]]
        else:
            lines.append("Passes if a judge model agrees with every one of these:")
            lines.append("")
            lines += [f"- {check}" for check in case["checks"]]
            for name, rows in truth["facts"].items():
                lines += ["", f"Facts given to the judge (`{name}`):", ""]
                shown = rows if len(rows) <= 8 else rows[:4] + rows[-4:]
                body = "\n".join(str(r) for r in shown)
                if len(rows) > 8:
                    body += f"\n... {len(rows)} rows in total, first and last four shown"
                lines.append(_fence(body))
        if case.get("frozen_only"):
            lines += ["", "Runs on the frozen snapshot only (the checks describe this point in time)."]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path
