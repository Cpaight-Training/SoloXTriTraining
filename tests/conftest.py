"""Keep every test away from the real data folder: the athlete's goals, coach
notes, and the app's push keys and subscriptions live under data/, which tests
must neither read nor write."""

import pytest

from tip import coach, lifts, notes, profile
from tip.web import push, recap, schedule


@pytest.fixture(autouse=True)
def private_files_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(profile, "PROFILE_PATH", tmp_path / "profile.json")
    monkeypatch.setattr(notes, "NOTES_PATH", tmp_path / "coach_notes.md")
    monkeypatch.setattr(coach, "NOTES_PATH", tmp_path / "coach_notes.md")
    monkeypatch.setattr(lifts, "LIFTS_PATH", tmp_path / "lifts.json")
    monkeypatch.setattr(lifts, "SPLIT_PATH", tmp_path / "lift_split.json")
    monkeypatch.setattr(schedule, "DRAFT_PATH", tmp_path / "lift_draft.json")
    monkeypatch.setattr(recap, "RECAPS_PATH", tmp_path / "recaps.json")
    push_dir = tmp_path / "push"
    monkeypatch.setattr(push, "PUSH_DIR", push_dir)
    monkeypatch.setattr(push, "KEY_PATH", push_dir / "vapid_private.pem")
    monkeypatch.setattr(push, "SUBS_PATH", push_dir / "subscriptions.json")
    monkeypatch.setattr(push, "STATE_PATH", push_dir / "state.json")
