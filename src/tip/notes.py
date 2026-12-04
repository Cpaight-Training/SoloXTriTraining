"""The coach's notes about the athlete: personal context the data cannot show.

Kept in data/coach_notes.md (git-ignored), one note per "- " line, and read
into the coach's instructions at the start of each conversation.

The coach can only propose a note. It is written here only when the athlete
confirms it (the Save button in the app, or "y" in the terminal), so nothing
the model says becomes a standing instruction without the athlete's say.
"""

import os
import threading

from tip.config import DATA_DIR

NOTES_PATH = DATA_DIR / "coach_notes.md"
MAX_NOTE_CHARS = 400
MAX_NOTES = 60

_lock = threading.Lock()


class NoteError(ValueError):
    pass


def clean(text: object) -> str:
    """One note as a single line, or raise NoteError."""
    if not isinstance(text, str):
        raise NoteError("A note must be text.")
    note = " ".join(text.split())  # newlines would split it into several notes
    if note.startswith("- "):
        note = note[2:]
    if not note:
        raise NoteError("The note is empty.")
    if len(note) > MAX_NOTE_CHARS:
        raise NoteError(f"Keep a note under {MAX_NOTE_CHARS} characters.")
    return note


def load() -> list[str]:
    if not NOTES_PATH.exists():
        return []
    lines = NOTES_PATH.read_text(encoding="utf-8").splitlines()
    return [line[2:].strip() for line in lines if line.startswith("- ") and line[2:].strip()]


def _save(notes: list[str]) -> None:
    NOTES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = NOTES_PATH.with_suffix(".md.tmp")
    tmp.write_text("".join(f"- {n}\n" for n in notes), encoding="utf-8")
    os.replace(tmp, NOTES_PATH)


def add(text: object) -> list[str]:
    note = clean(text)
    with _lock:
        notes = load()
        if note not in notes:
            if len(notes) >= MAX_NOTES:
                raise NoteError(f"That's {MAX_NOTES} notes. Remove an old one first.")
            notes.append(note)
            _save(notes)
        return notes


def remove(text: object) -> list[str]:
    if not isinstance(text, str):
        raise NoteError("A note must be text.")
    with _lock:
        notes = [n for n in load() if n != text.strip()]
        _save(notes)
        return notes
