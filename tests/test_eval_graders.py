"""The code grader must pass right answers and fail wrong, empty and evasive ones."""

from tip.eval_run import grade_numbers, mentions_date, numbers_in


def test_numbers_are_found_in_prose():
    text = "You rode 7 h 18 min over 1,752 m at 120-135 bpm; form is -6.3, up +5.2 since Nov 26."
    found = numbers_in(text)
    for wanted in (7.3, 1752, 120, 135, -6.3, 5.2, 26):
        assert any(abs(n - wanted) < 1e-9 for n in found), wanted


def test_dates_match_common_forms_only():
    for text in ("on Nov 26", "November 26th", "Nov. 26", "26 November", "the 26th of Nov", "11/26", "2026-11-26"):
        assert mentions_date(text, "2026-11-26"), text
    for text in ("on Nov 2", "November 6", "Dec 26", "126 days"):
        assert not mentions_date(text, "2026-11-26"), text


def test_grade_requires_every_expected_value():
    expected = [
        {"column": "planned", "value": 4.84, "tol": 0.1},
        {"column": "actual", "value": 1.7, "tol": 0.1},
    ]
    assert grade_numbers("4.8 h were planned and you did 1.7 h.", expected)[0] == 1
    assert grade_numbers("4.8 h were planned.", expected)[0] == 0
    assert grade_numbers("", expected)[0] == 0
    assert grade_numbers("I don't know.", expected)[0] == 0
    assert grade_numbers("About 9 hours planned, 3 done.", expected)[0] == 0


def test_text_and_date_expectations():
    expected = [
        {"column": "month", "value": "August", "kind": "text"},
        {"column": "date", "value": "2026-12-14", "kind": "date"},
    ]
    assert grade_numbers("Your biggest month was august; Base II starts Dec 14.", expected)[0] == 1
    assert grade_numbers("Your biggest month was July; Base II starts Dec 14.", expected)[0] == 0


def test_each_case_runs_on_the_snapshot_it_names(tmp_path, monkeypatch):
    from tip import evaluate

    for name in ("2026-11-30", "2026-12-03"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "warehouse.duckdb").touch()
    monkeypatch.setattr(evaluate, "SNAPSHOT_DIR", tmp_path)
    cases = {c["id"]: c for c in evaluate.load_cases()}
    old, new = cases["fact-bike-hours-october"], cases["fuel-calories-today"]
    # A newer snapshot must not move older cases onto newer data.
    assert evaluate.source_for(old, "snapshot")[0] == tmp_path / "2026-11-30" / "warehouse.duckdb"
    assert evaluate.source_for(new, "snapshot")[0] == tmp_path / "2026-12-03" / "warehouse.duckdb"
    assert evaluate.source_for(new, "live")[0] == evaluate.DB_PATH
