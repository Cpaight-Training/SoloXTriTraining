"""The athlete's lifting log and the next session's targets.

Logged from chat: the coach turns "bench 225x5, 205x9" into a log entry
through its log_lifts tool, and the athlete can undo any entry. Kept in
data/lifts.json (git-ignored, like all health data), not in the warehouse:
the warehouse is rebuilt from Garmin, and a lift logged mid-conversation has
to be readable straight away.

Progression is deterministic code, not the model's arithmetic. The scheme is
a heavy top set and one lighter back-off set:

    top set    4-6 reps, stopping 0-2 short of failure
    back-off   about 10% lighter, 8-10 reps

Double progression: add reps at the same weight until the top set reaches 6,
then add weight (5 lb upper body, 10 lb lower). A top set that beats the range
jumps by its estimated one-rep max instead; one under 4 drops 5%. Deload weeks
(from the training plan) get the top set only, at 85% and well short of
failure, and do not count as the basis for the next session.

The athlete's split (Upper A, Lower A, Upper B, Lower B) lives in
data/lift_split.json: each day's exercises in order, some untracked
(isometric holds, band work). The next day is the one after the last logged
day in that rotation, so a schedule shift needs no setting.
"""

import json
import os
import threading
import uuid
from datetime import date, datetime
from typing import Literal

from typing_extensions import TypedDict

from tip.config import DATA_DIR, SEEDS_DIR

LIFTS_PATH = DATA_DIR / "lifts.json"
SPLIT_PATH = DATA_DIR / "lift_split.json"

TOP_REPS = (4, 6)
BACKOFF_REPS = (8, 10)
BACKOFF_SHARE = 0.90
DELOAD_SHARE = 0.85
DROP_SHARE = 0.95
INCREMENT_LB = {"upper": 5.0, "lower": 10.0}
MAX_SETS = 12
MAX_EXERCISES = 20

_lock = threading.Lock()


class LiftError(ValueError):
    pass


class LiftSet(TypedDict):
    weight_lb: float
    reps: int


class Exercise(TypedDict):
    name: str
    region: Literal["upper", "lower"]
    sets: list[LiftSet]


# ---------- storage ----------


def load() -> list[dict]:
    """Every log entry, oldest first."""
    if not LIFTS_PATH.exists():
        return []
    return json.loads(LIFTS_PATH.read_text(encoding="utf-8")).get("logs", [])


def _save(logs: list[dict]) -> None:
    LIFTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = LIFTS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"logs": logs}, indent=1), encoding="utf-8")
    os.replace(tmp, LIFTS_PATH)


def name_key(name: str) -> str:
    return " ".join(str(name).lower().split())


def _clean_exercise(raw: dict) -> dict:
    name = " ".join(str(raw.get("name", "")).split())
    if not name or len(name) > 60:
        raise LiftError("Each exercise needs a name under 60 characters.")
    region = raw.get("region")
    if region not in INCREMENT_LB:
        raise LiftError(f"{name}: region must be upper or lower.")
    sets = raw.get("sets") or []
    if not sets or len(sets) > MAX_SETS:
        raise LiftError(f"{name}: log 1 to {MAX_SETS} sets.")
    clean = []
    for s in sets:
        weight, reps = float(s["weight_lb"]), int(s["reps"])
        if not (0 <= weight <= 1500) or not (1 <= reps <= 100):
            raise LiftError(f"{name}: {weight:g} lb x {reps} doesn't look right.")
        clean.append({"weight_lb": weight, "reps": reps})
    return {"name": name, "region": region, "sets": clean}


def load_split() -> list[dict]:
    """[{'name': 'Upper A', 'exercises': [{'name', 'region', 'tracked', 'note'}]}] in rotation order."""
    if not SPLIT_PATH.exists():
        return []
    return json.loads(SPLIT_PATH.read_text(encoding="utf-8")).get("days", [])


def split_day(name: str | None) -> dict | None:
    if not name:
        return None
    return next((d for d in load_split() if name_key(d["name"]) == name_key(name)), None)


def add(exercises: list[dict], day: date | None = None, split: str | None = None) -> dict:
    """Log one session's lifts, optionally as one day of the split. Returns
    the entry (with its id, for undo)."""
    if not exercises or len(exercises) > MAX_EXERCISES:
        raise LiftError(f"Log 1 to {MAX_EXERCISES} exercises at a time.")
    day = day or date.today()
    if day > date.today():
        raise LiftError("That date is in the future.")
    cleaned = [_clean_exercise(e) for e in exercises]
    if split and split_day(split) is None:
        names = ", ".join(d["name"] for d in load_split()) or "none set"
        raise LiftError(f"No split day called {split!r} (days: {names}).")
    with _lock:
        logs = load()
        # Keep each exercise under the name it was first logged with.
        known = {name_key(e["name"]): e["name"] for log in logs for e in log["exercises"]}
        for e in cleaned:
            e["name"] = known.get(name_key(e["name"]), e["name"])
        entry = {
            "id": uuid.uuid4().hex[:10],
            "date": day.isoformat(),
            "logged_at": datetime.now().isoformat(timespec="seconds"),
            "exercises": cleaned,
        }
        if split:
            entry["day"] = split_day(split)["name"]
        logs.append(entry)
        _save(logs)
    return entry


def undo(entry_id: str) -> bool:
    with _lock:
        logs = load()
        kept = [log for log in logs if log["id"] != entry_id]
        if len(kept) == len(logs):
            return False
        _save(kept)
        return True


def summary(entry: dict) -> str:
    """'Bench Press 225x5, 205x9; Squat 315x5' for a log entry."""
    parts = []
    for e in entry["exercises"]:
        sets = ", ".join(f"{s['weight_lb']:g}x{s['reps']}" for s in e["sets"])
        parts.append(f"{e['name']} {sets}")
    return "; ".join(parts)


# ---------- plan weeks ----------


def _deload_weeks() -> list[tuple[date, date]]:
    import csv
    from datetime import timedelta

    path = SEEDS_DIR / "plan_weeks.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [
            (start := date.fromisoformat(row["week_start"]), start + timedelta(days=6))
            for row in csv.DictReader(f)
            if row.get("week_type") == "deload"
        ]


def is_deload(day: date, weeks: list[tuple[date, date]] | None = None) -> bool:
    weeks = _deload_weeks() if weeks is None else weeks
    return any(start <= day <= end for start, end in weeks)


# ---------- progression ----------


def round_down_5(weight: float) -> float:
    return float(int(weight // 5) * 5)


def round_5(weight: float) -> float:
    return float(int(weight / 5 + 0.5) * 5)


def est_1rm(weight: float, reps: int) -> float:
    """Epley. Only used to size a jump, never shown as a max."""
    return weight * (1 + reps / 30)


def split_sets(sets: list[dict]) -> tuple[dict, list[dict]]:
    """The top set is the heaviest (most reps breaks a tie); the rest are back-offs."""
    top = max(sets, key=lambda s: (s["weight_lb"], s["reps"]))
    rest = list(sets)
    rest.remove(top)
    return top, rest


def next_targets(sessions: list[dict], region: str, deload: bool) -> dict:
    """Targets for the next session from this exercise's past sessions
    (oldest first, each {'date', 'sets'}), skipping deload-week sessions."""
    inc = INCREMENT_LB[region]
    top, backoffs = split_sets(sessions[-1]["sets"])
    w, r = top["weight_lb"], top["reps"]

    if r >= TOP_REPS[1]:
        top_w = max(w + inc, round_down_5(est_1rm(w, r) / est_1rm(1, TOP_REPS[1])))
        why = f"hit {r} at {w:g}, so the weight goes up"
    elif r >= TOP_REPS[0]:
        top_w = w
        why = f"{r} reps at {w:g}: same weight, aim for {r + 1}"
    else:
        top_w = round_5(w * DROP_SHARE)
        why = f"only {r} at {w:g}, so drop about 5% and build back"

    if deload:
        return {
            "deload": True,
            "top_set": {"weight_lb": round_5(top_w * DELOAD_SHARE), "reps": f"{TOP_REPS[0]}-{TOP_REPS[1]}",
                        "effort": "stop 3-4 reps short of failure"},
            "backoff_set": None,
            "why": f"deload week: one set at about 85% of {top_w:g}, no back-off set",
        }

    back_w = round_5(top_w * BACKOFF_SHARE)
    if backoffs:
        last_back = backoffs[-1]
        if last_back["reps"] >= BACKOFF_REPS[1] and last_back["weight_lb"] >= back_w:
            back_w = last_back["weight_lb"] + inc
        elif last_back["reps"] < BACKOFF_REPS[0]:
            back_w = min(back_w, last_back["weight_lb"])
    return {
        "deload": False,
        "top_set": {"weight_lb": top_w, "reps": f"{TOP_REPS[0]}-{TOP_REPS[1]}",
                    "effort": "stop 0-2 reps short of failure"},
        "backoff_set": {"weight_lb": back_w, "reps": f"{BACKOFF_REPS[0]}-{BACKOFF_REPS[1]}"},
        "why": why,
    }


def by_exercise(logs: list[dict]) -> dict[str, dict]:
    """{name: {'region', 'sessions': [{'date', 'sets'}...]}} in date order."""
    out: dict[str, dict] = {}
    for log in sorted(logs, key=lambda x: (x["date"], x["logged_at"])):
        for e in log["exercises"]:
            item = out.setdefault(e["name"], {"region": e["region"], "sessions": []})
            item["region"] = e["region"]
            item["sessions"].append({"date": log["date"], "sets": e["sets"]})
    return out


def next_split_day(logs: list[dict] | None = None) -> str | None:
    """The day after the last logged split day, in rotation order."""
    days = [d["name"] for d in load_split()]
    if not days:
        return None
    logs = load() if logs is None else logs
    done = [log for log in sorted(logs, key=lambda x: (x["date"], x["logged_at"])) if log.get("day") in days]
    if not done:
        return days[0]
    return days[(days.index(done[-1]["day"]) + 1) % len(days)]


def targets(day: date | None = None, exercise: str | None = None, split: str | None = None) -> dict:
    """Next-session targets for every logged exercise, one exercise, or one
    split day (in that day's order, untracked moves included), with the last
    few sessions as history."""
    day = day or date.today()
    weeks = _deload_weeks()
    deload = is_deload(day, weeks)
    logs = load()
    out = {"date": day.isoformat(), "deload_week": deload,
           "split_days": [d["name"] for d in load_split()], "next_split_day": next_split_day(logs),
           "exercises": []}
    history = by_exercise(logs)
    wanted = None
    if split:
        chosen = split_day(split)
        if chosen is None:
            raise LiftError(f"No split day called {split!r} (days: {', '.join(out['split_days']) or 'none set'}).")
        out["split_day"] = chosen["name"]
        wanted = chosen["exercises"]
        for e in wanted:
            if not e.get("tracked", True):
                continue
            item = history.get(e["name"])
            if item is None:
                history[e["name"]] = {"region": e["region"], "sessions": []}
    for name, item in history.items():
        if exercise and name_key(exercise) != name_key(name):
            continue
        if wanted is not None and name not in {e["name"] for e in wanted}:
            continue
        if not item["sessions"]:
            out["exercises"].append({"name": name, "region": item["region"], "last_sessions": [],
                                     "next": None, "note": "no sessions logged yet: the first one sets the start"})
            continue
        basis = [s for s in item["sessions"] if not is_deload(date.fromisoformat(s["date"]), weeks)]
        basis = basis or item["sessions"]
        recent = item["sessions"][-4:]
        out["exercises"].append({
            "name": name,
            "region": item["region"],
            "last_sessions": [
                {"date": s["date"], "sets": ", ".join(f"{x['weight_lb']:g}x{x['reps']}" for x in s["sets"]),
                 "top_set_est_1rm": round(est_1rm(**_wr(split_sets(s["sets"])[0])))}
                for s in recent
            ],
            "next": next_targets(basis, item["region"], deload),
        })
    if wanted is not None:
        by_name = {e["name"]: e for e in out["exercises"]}
        out["exercises"] = []
        for e in wanted:
            if not e.get("tracked", True):
                out["exercises"].append({"name": e["name"], "untracked": True, "note": e.get("note", "")})
            elif e["name"] in by_name:
                if e.get("note"):
                    by_name[e["name"]]["note"] = e["note"]
                out["exercises"].append(by_name[e["name"]])
    return out


def _wr(s: dict) -> dict:
    return {"weight": s["weight_lb"], "reps": s["reps"]}
