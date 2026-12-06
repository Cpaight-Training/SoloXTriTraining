"""The web app: sign-in is enforced, cross-site requests are refused, the
dashboard and chat work, and the daily cap holds. No real API or Google calls."""

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from tip import config
from tip.web import app as web_app
from tip.web import settings as web_settings

PUBLIC = "https://coach.example.test"


class FakeCoach:
    """Stands in for the real coach: records questions, reports one lookup."""

    instances = []

    def __init__(self):
        self.questions = []
        FakeCoach.instances.append(self)

    def ask(self, question, on_step=None):
        self.questions.append(question)
        if on_step:
            on_step("get_status", {})

        class Reply:
            text = f"**Answer** to: {question}"
            tool_calls = [{"name": "get_status", "input": {}}]
            cost_usd = 0.01
            # "remember: X" makes the fake coach propose X as a note
            proposed_notes = [question.split("remember:", 1)[1].strip()] if "remember:" in question else []
            logged_lifts = []

        return Reply()


def make_settings(**overrides):
    base = web_settings.Settings(
        dev=False,
        google_client_id="id",
        google_client_secret="secret",
        allowed_emails=frozenset({"athlete@example.test"}),
        session_secret="x" * 40,
        public_url=PUBLIC,
        daily_question_limit=3,
        sync_interval_minutes=0,
    )
    return replace(base, **overrides)


@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    """A tiny real warehouse built by the normal loader."""
    from tip import load

    raw = tmp_path / "raw" / "activities"
    raw.mkdir(parents=True)
    (raw / "1.json").write_text(json.dumps({
        "source": "garmin", "endpoint": "activities", "key": "1",
        "fetched_at": "2026-01-02T12:00:00+00:00", "complete": True,
        "payload": {"activityId": 1, "startTimeLocal": "2026-01-01 07:00:00",
                    "activityType": {"typeKey": "running"}, "duration": 3600.0, "averageHR": 140.0},
    }), encoding="utf-8")
    db = tmp_path / "warehouse.duckdb"
    monkeypatch.setattr(load, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(load, "DB_PATH", db)
    load.run()
    monkeypatch.setattr(config, "DB_PATH", db)
    return db


def signed_in_client(settings=None, make_coach=FakeCoach):
    """A client whose session holds an allowed user, via a test-only route."""
    settings = settings or make_settings()
    app = web_app.create_app(settings, make_coach=make_coach)

    @app.get("/__test_login")
    async def _login(request: web_app.Request):
        request.session["user"] = "athlete@example.test"
        return {"ok": True}

    client = TestClient(app, base_url=PUBLIC)
    client.get("/__test_login")
    return client


def chat(client, message, conversation_id=None, origin=PUBLIC):
    headers = {"Origin": origin} if origin else {}
    return client.post("/api/chat", json={"message": message, "conversation_id": conversation_id}, headers=headers)


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


# ---------- settings fail closed ----------


def test_refuses_to_start_without_sign_in(monkeypatch):
    for name in ("TIP_DEV", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "ALLOWED_EMAILS", "SESSION_SECRET", "PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(web_settings.SettingsError):
        web_settings.load()


def test_refuses_a_short_session_secret(monkeypatch):
    monkeypatch.delenv("TIP_DEV", raising=False)
    for name, value in [("GOOGLE_CLIENT_ID", "id"), ("GOOGLE_CLIENT_SECRET", "s"),
                        ("ALLOWED_EMAILS", "a@b.test"), ("SESSION_SECRET", "short"), ("PUBLIC_URL", PUBLIC)]:
        monkeypatch.setenv(name, value)
    with pytest.raises(web_settings.SettingsError):
        web_settings.load()


# ---------- sign-in is enforced ----------


def test_signed_out_requests_are_refused(warehouse):
    client = TestClient(web_app.create_app(make_settings(), make_coach=FakeCoach), base_url=PUBLIC)
    assert client.get("/api/today").status_code == 401
    assert chat(client, "hi").status_code == 401
    page = client.get("/", follow_redirects=False)
    assert page.status_code in (302, 307) and page.headers["location"].endswith("/login")
    assert client.get("/api/health").json() == {"ok": True}


def test_security_headers(warehouse):
    client = signed_in_client()
    response = client.get("/api/today")
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"
    assert "max-age" in response.headers["strict-transport-security"]


# ---------- the API ----------


def test_today_returns_the_dashboard(warehouse):
    data = signed_in_client().get("/api/today").json()
    assert data["readiness"] is None or "signal" in data["readiness"]
    assert {"fitness", "week", "race", "sync"} <= data.keys()


def test_today_says_so_while_the_first_sync_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "missing.duckdb")
    response = signed_in_client().get("/api/today")
    assert response.status_code == 503


def test_chat_streams_progress_then_the_answer_and_keeps_the_conversation(warehouse):
    FakeCoach.instances.clear()
    client = signed_in_client()
    first = events(chat(client, "Should I train today?"))
    assert [e["type"] for e in first] == ["start", "status", "answer"]
    assert first[1]["text"] == "Checking today's readiness and plan"
    assert first[2]["text"] == "**Answer** to: Should I train today?"
    conversation = first[0]["conversation_id"]

    second = events(chat(client, "And tomorrow?", conversation))
    assert second[0]["conversation_id"] == conversation
    assert len(FakeCoach.instances) == 1  # same coach, so follow-ups have context
    assert FakeCoach.instances[0].questions == ["Should I train today?", "And tomorrow?"]


def test_cross_site_requests_are_refused(warehouse):
    client = signed_in_client()
    assert chat(client, "hi", origin="https://evil.example").status_code == 403
    assert chat(client, "hi", origin=None).status_code == 403


def test_daily_cap(warehouse):
    client = signed_in_client(make_settings(daily_question_limit=2))
    assert chat(client, "one").status_code == 200
    assert chat(client, "two").status_code == 200
    capped = chat(client, "three")
    assert capped.status_code == 429 and "daily limit" in capped.json()["detail"]


def test_question_length_is_limited(warehouse):
    assert chat(signed_in_client(), "x" * 2001).status_code == 422


# ---------- Google sign-in callback ----------


@pytest.mark.parametrize(
    "userinfo, allowed",
    [
        ({"email": "athlete@example.test", "email_verified": True}, True),
        ({"email": "ATHLETE@example.test", "email_verified": True}, True),
        ({"email": "athlete@example.test", "email_verified": False}, False),
        ({"email": "someone.else@example.test", "email_verified": True}, False),
    ],
)
def test_only_the_allowed_verified_account_gets_in(warehouse, monkeypatch, userinfo, allowed):
    from authlib.integrations.starlette_client import StarletteOAuth2App

    async def fake_token(self, request, **kwargs):
        return {"userinfo": userinfo}

    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", fake_token)
    client = TestClient(web_app.create_app(make_settings(), make_coach=FakeCoach), base_url=PUBLIC)
    response = client.get("/auth/callback", follow_redirects=False)
    if allowed:
        assert response.status_code in (302, 307)
        assert client.get("/api/today").status_code == 200
    else:
        assert response.status_code == 403
        assert client.get("/api/today").status_code == 401


def test_a_failed_question_does_not_use_up_the_daily_cap(warehouse):
    class BrokenCoach(FakeCoach):
        def ask(self, question, on_step=None):
            raise RuntimeError("boom")

    settings = make_settings(daily_question_limit=1)
    app = web_app.create_app(settings, make_coach=BrokenCoach)

    @app.get("/__test_login")
    async def _login(request: web_app.Request):
        request.session["user"] = "athlete@example.test"
        return {"ok": True}

    client = TestClient(app, base_url=PUBLIC)
    client.get("/__test_login")
    for _ in range(3):  # each failure is refunded, so the cap of 1 is never hit
        response = chat(client, "hi")
        assert response.status_code == 200
        assert events(response)[-1]["type"] == "error"


def test_out_of_credit_message_is_plain():
    from tip.coach import explain_api_error

    message = explain_api_error(Exception("Your credit balance is too low to access the Anthropic API."))
    assert message.startswith("Your Anthropic API credit has run out")
    assert "{" not in message


# ---------- goals and notifications ----------

from datetime import date, datetime, timedelta

from tip import profile as profile_mod
from tip.web import push

FCM = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc123",
       "keys": {"p256dh": "BPublicKeyStandIn", "auth": "authSecret"}}


def test_goals_load_save_and_validate(warehouse):
    client = signed_in_client()
    first = client.get("/api/profile").json()
    assert first["profile"]["target_weight_lb"] is None
    assert len(first["push_public_key"]) > 80            # a P-256 public key, base64url
    assert first["phones_subscribed"] == 0

    saved = client.post("/api/profile", json={"target_weight_lb": 180, "weigh_in_days": [0, 3]},
                        headers={"Origin": PUBLIC})
    assert saved.status_code == 200
    assert profile_mod.load().target_weight_lb == 180.0
    assert client.get("/api/today").status_code == 200   # the rebuilt warehouse still serves

    bad = client.post("/api/profile", json={"target_weight_lb": 20}, headers={"Origin": PUBLIC})
    assert bad.status_code == 422
    assert profile_mod.load().target_weight_lb == 180.0  # unchanged


def test_goals_refuse_cross_site_and_signed_out(warehouse):
    client = signed_in_client()
    assert client.post("/api/profile", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
    anon = TestClient(web_app.create_app(make_settings(), make_coach=FakeCoach), base_url=PUBLIC)
    assert anon.get("/api/profile").status_code == 401


def test_push_subscriptions_only_accept_real_push_services(warehouse):
    client = signed_in_client()
    hdr = {"Origin": PUBLIC}
    for endpoint in ["http://fcm.googleapis.com/x", "https://169.254.169.254/latest",
                     "https://evil.example/fcm.googleapis.com", "https://fcm.googleapis.com.evil.example/x"]:
        r = client.post("/api/push/subscribe", json={**FCM, "endpoint": endpoint}, headers=hdr)
        assert r.status_code == 422, endpoint
    assert client.post("/api/push/subscribe", json=FCM, headers=hdr).json()["phones_subscribed"] == 1
    assert client.post("/api/push/subscribe", json=FCM, headers=hdr).json()["phones_subscribed"] == 1  # no duplicates
    apple = {**FCM, "endpoint": "https://web.push.apple.com/QGxyz"}
    assert client.post("/api/push/subscribe", json=apple, headers=hdr).json()["phones_subscribed"] == 2
    assert client.post("/api/push/unsubscribe", json={"endpoint": FCM["endpoint"]}, headers=hdr).json()["phones_subscribed"] == 1


def test_push_key_is_created_once_and_kept_private(warehouse):
    first = push.public_key()
    assert push.public_key() == first
    assert push.KEY_PATH.exists()


def test_service_worker_is_served_from_the_root(warehouse):
    client = signed_in_client()
    r = client.get("/sw.js")
    assert r.status_code == 200 and "showNotification" in r.text
    assert r.headers["content-type"].startswith("text/javascript")


@pytest.mark.parametrize("now, last_sent, weighed, due", [
    (datetime(2026, 12, 7, 7, 30), None, False, True),             # Monday, after 07:00
    (datetime(2026, 12, 7, 6, 59), None, False, False),            # too early
    (datetime(2026, 12, 7, 10, 1), None, False, False),            # window over
    (datetime(2026, 12, 8, 7, 30), None, False, False),            # Tuesday: not a weigh-in day
    (datetime(2026, 12, 7, 7, 30), date(2026, 12, 7), False, False),  # already sent today
    (datetime(2026, 12, 7, 7, 30), None, True, False),             # already weighed in
])
def test_reminder_timing(now, last_sent, weighed, due):
    p = profile_mod.validate({"weigh_in_days": [0, 3], "reminder_time": "07:00"})
    assert push.reminder_due(now, p, last_sent, weighed) is due


def test_reminders_can_be_switched_off():
    p = profile_mod.validate({"weigh_in_days": [0], "reminders": False})
    assert push.reminder_due(datetime(2026, 12, 7, 7, 30), p, None, False) is False


# ---------- coach notes ----------


def _events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_a_proposed_note_is_saved_only_when_the_athlete_confirms(warehouse):
    from tip import notes

    client = signed_in_client()
    answer = _events(client.post("/api/chat", json={"message": "remember: Sore left knee since Dec 4"},
                                 headers={"Origin": PUBLIC}))[-1]
    assert answer["proposed_notes"] == ["Sore left knee since Dec 4"]
    assert notes.load() == []                                  # proposing saves nothing

    saved = client.post("/api/notes", json={"note": "Sore left knee\nsince Dec 4"}, headers={"Origin": PUBLIC})
    assert saved.json()["notes"] == ["Sore left knee since Dec 4"]   # one line, always
    assert client.get("/api/notes").json()["notes"] == ["Sore left knee since Dec 4"]
    assert notes.NOTES_PATH.read_text(encoding="utf-8") == "- Sore left knee since Dec 4\n"

    gone = client.post("/api/notes/remove", json={"note": "Sore left knee since Dec 4"}, headers={"Origin": PUBLIC})
    assert gone.json()["notes"] == []


def test_notes_are_validated_and_guarded(warehouse):
    client = signed_in_client()
    assert client.post("/api/notes", json={"note": "x" * 401}, headers={"Origin": PUBLIC}).status_code == 422
    assert client.post("/api/notes", json={"note": "   "}, headers={"Origin": PUBLIC}).status_code == 422
    assert client.post("/api/notes", json={"note": "ok"}, headers={"Origin": "https://evil.example"}).status_code == 403
    signed_out = TestClient(web_app.create_app(make_settings(), make_coach=FakeCoach))
    assert signed_out.get("/api/notes").status_code == 401


def test_the_note_tool_only_collects_proposals():
    from tip import coach, notes

    proposals = []
    tool = coach.note_tool(proposals)
    result = tool.call({"note": "Travel to Denver Jan 8 to 12, hotel gym only"})
    assert proposals == ["Travel to Denver Jan 8 to 12, hotel gym only"]
    assert "not saved" in result.lower()
    assert notes.load() == []


# ---------- the morning briefing ----------


@pytest.mark.parametrize("now, last_sent, due", [
    (datetime(2026, 12, 7, 6, 29), None, False),              # before the set time
    (datetime(2026, 12, 7, 6, 30), None, True),
    (datetime(2026, 12, 7, 10, 29), None, True),
    (datetime(2026, 12, 7, 10, 31), None, False),             # window closed
    (datetime(2026, 12, 7, 7, 0), date(2026, 12, 7), False),  # already sent today
])
def test_briefing_timing(now, last_sent, due):
    p = profile_mod.validate({"briefing_time": "06:30"})
    assert push.briefing_due(now, p, last_sent) is due
    assert push.briefing_due(now, profile_mod.validate({"briefing": False}), None) is False


@pytest.fixture
def phone(monkeypatch):
    sent = []
    monkeypatch.setattr(push, "subscriptions", lambda: [{"endpoint": "https://web.push.apple.com/x"}])
    monkeypatch.setattr(push, "send", lambda title, body, subject, url="/": sent.append((title, body)) or 1)
    return sent


def _readiness(monkeypatch, **values):
    today = {"signal": "green", "reasons": "", "night_synced": True, "target_kcal": 3100.0,
             "protein_g": 160.0, "carbs_g": 420.0, "fat_g": 80.0, **values}
    monkeypatch.setattr(push, "_today", lambda day: today)


def test_briefing_waits_for_last_nights_data_without_hammering_garmin(phone, monkeypatch):
    _readiness(monkeypatch, night_synced=False)
    syncs = []
    at = datetime(2026, 12, 7, 6, 35)
    assert not push.check_briefing(PUBLIC, lambda: syncs.append(1), ask=lambda q: "x", now=at)
    assert not push.check_briefing(PUBLIC, lambda: syncs.append(1), ask=lambda q: "x", now=at + timedelta(minutes=10))
    assert len(syncs) == 1                                     # at most one sync per 20 minutes
    assert not push.check_briefing(PUBLIC, lambda: syncs.append(1), ask=lambda q: "x", now=at + timedelta(minutes=25))
    assert len(syncs) == 2 and phone == []
    # after three hours it goes out anyway
    assert push.check_briefing(PUBLIC, lambda: None, ask=lambda q: "Data not synced yet. Ride 60 min easy.",
                               now=at + timedelta(hours=3))
    assert phone == [("Green: train as planned", "Data not synced yet. Ride 60 min easy.")]


def test_briefing_is_plain_short_text_and_sent_once(phone, monkeypatch):
    _readiness(monkeypatch, signal="amber")
    long = "**Easy 60 min Zone 2 ride** (123–143 bpm), no intervals. " + "Eat 3,100 kcal today. " * 20
    at = datetime(2026, 12, 7, 6, 40)
    assert push.check_briefing(PUBLIC, lambda: None, ask=lambda q: long, now=at)
    assert not push.check_briefing(PUBLIC, lambda: None, ask=lambda q: long, now=at + timedelta(minutes=5))
    [(title, body)] = phone
    assert title == "Amber: easy only today"
    assert body.startswith("Easy 60 min Zone 2 ride (123–143 bpm)")
    assert "*" not in body and len(body) <= push.BRIEFING_MAX_CHARS and body.endswith("…")


def test_briefing_falls_back_to_plain_targets_if_the_coach_fails(phone, monkeypatch):
    _readiness(monkeypatch, signal="red", reasons="resting HR 6 above baseline")

    def broken(question):
        raise RuntimeError("API down")

    assert push.check_briefing(PUBLIC, lambda: None, ask=broken, now=datetime(2026, 12, 7, 7, 0))
    [(title, body)] = phone
    assert title == "Red: easy or rest today"
    assert body == "resting HR 6 above baseline. Eat 3,100 kcal: 160 g protein, 420 g carbs, 80 g fat."


# ---------- workouts without heart rate ----------


def test_a_workout_without_heart_rate_is_reported_once(phone, tmp_path, monkeypatch):
    import shutil

    from tests.test_analytics import START, land_ride_without_hr, land_watch_log
    from tip import load

    raw = tmp_path / "raw"
    seeds = tmp_path / "seeds"
    shutil.copytree(config.SEEDS_DIR, seeds)
    (seeds / "sport_map.csv").write_text("garmin_type,discipline,is_triathlon\nrunning,run,true\n", encoding="utf-8")
    db = tmp_path / "warehouse.duckdb"
    for module, name, value in ((load, "RAW_DIR", raw), (load, "SEEDS_DIR", seeds),
                                (load, "DB_PATH", db), (config, "DB_PATH", db)):
        monkeypatch.setattr(module, name, value)
    land_ride_without_hr(raw, 1, START)                                   # filled from the watch
    land_watch_log(raw, START, lambda minute: 130)
    land_ride_without_hr(raw, 2, START + timedelta(days=1))               # no heart rate anywhere
    load.run()

    push._write_json(push.STATE_PATH, {"alerted_activities": []})
    day2_ride_ends = datetime.combine(START + timedelta(days=1), datetime.min.time()) + timedelta(hours=8)
    assert push.check_workout_alerts(PUBLIC, now=day2_ride_ends + timedelta(minutes=30)) == 1
    assert "watch's all-day log (avg 130 bpm)" in phone[0][1]
    # the ride with nothing is reported once the watch log has had time to arrive
    assert push.check_workout_alerts(PUBLIC, now=day2_ride_ends + timedelta(hours=3)) == 1
    assert "isn't counted in your training load" in phone[1][1]
    assert push.check_workout_alerts(PUBLIC, now=day2_ride_ends + timedelta(hours=4)) == 0


def test_workout_alerts_start_without_a_backlog(phone, warehouse):
    assert push.check_workout_alerts(PUBLIC) == 0
    assert push._read_json(push.STATE_PATH, {})["alerted_activities"] == []


def test_opening_the_app_syncs_when_the_data_is_old(warehouse, monkeypatch):
    from tip import refresh
    from tip.web import scheduler

    runs = []
    monkeypatch.setattr(scheduler, "run_once", lambda: runs.append(1))
    client = signed_in_client(make_settings(sync_interval_minutes=60))

    monkeypatch.setattr(refresh, "last_sync", lambda: datetime.now() - timedelta(minutes=5))
    assert client.get("/api/today").json()["sync"]["running"] is False
    monkeypatch.setattr(refresh, "last_sync", lambda: datetime.now() - timedelta(minutes=40))
    assert client.get("/api/today").json()["sync"]["running"] is True
    for _ in range(50):
        if runs:
            break
        import time
        time.sleep(0.02)
    assert runs == [1]


def test_logged_lifts_reach_the_page_and_can_be_undone(warehouse, monkeypatch):
    from tip import lifts

    entry = lifts.add([{"name": "Bench Press", "region": "upper", "sets": [{"weight_lb": 225, "reps": 5}]}])

    class LiftCoach(FakeCoach):
        def ask(self, question, on_step=None):
            reply = super().ask(question, on_step)
            reply.logged_lifts = [{"id": entry["id"], "date": entry["date"], "summary": lifts.summary(entry)}]
            return reply

    client = signed_in_client(make_coach=LiftCoach)
    answer = _events(client.post("/api/chat", json={"message": "bench 225x5"}, headers={"Origin": PUBLIC}))[-1]
    assert answer["logged_lifts"][0]["summary"] == "Bench Press 225x5"

    assert client.post("/api/lifts/undo", json={"id": entry["id"]}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/lifts/undo", json={"id": entry["id"]}, headers={"Origin": PUBLIC}).json() == {"ok": True}
    assert lifts.load() == []
    assert client.post("/api/lifts/undo", json={"id": entry["id"]}, headers={"Origin": PUBLIC}).status_code == 404


def test_the_workout_screen_round_trip(warehouse, monkeypatch):
    import json as _json
    from datetime import date as _date, timedelta as _td

    from tip import lifts
    from tip.web import schedule

    lifts.SPLIT_PATH.write_text(_json.dumps({"days": [
        {"name": "Lower A", "exercises": [{"name": "SLDL", "region": "lower", "tracked": True}]},
        {"name": "Upper A", "exercises": [{"name": "Incline Press", "region": "upper", "tracked": True}]},
    ]}), encoding="utf-8")
    monkeypatch.setattr(schedule, "_lift_dates", lambda start, end: [
        start + _td(days=n) for n in range((end - start).days + 1)])
    client = signed_in_client()
    today = _date.today().isoformat()

    w = client.get("/api/workout").json()
    assert w["day"] == "Lower A" and w["can_log"] is True
    body = {"date": today, "day": "Lower A", "exercises": [{"name": "SLDL", "sets": [{"weight_lb": 375, "reps": 5}]}]}
    assert client.post("/api/workout/draft", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/workout/draft", json=body, headers={"Origin": PUBLIC}).json()["ok"] is True
    assert client.get("/api/workout").json()["draft"]["exercises"][0]["sets"] == [{"weight_lb": 375.0, "reps": 5}]

    done = client.post("/api/workout/finish", json=body, headers={"Origin": PUBLIC}).json()
    assert done["entry"]["summary"] == "SLDL 375x5"
    assert client.get("/api/workout").json()["logged"][0]["summary"] == "SLDL 375x5"
    assert client.get("/api/workout", params={"day": "Nope"}).status_code == 422
    assert client.get("/api/calendar", params={"start": today, "end": "2099-01-01"}).status_code == 422
    assert client.get("/api/calendar", params={"start": today, "end": today}).status_code == 200


# ---------- the Sunday week review ----------


@pytest.mark.parametrize("now, due", [
    (datetime(2026, 12, 13, 18, 59), False),   # Sunday, before the set time
    (datetime(2026, 12, 13, 19, 0), True),
    (datetime(2026, 12, 13, 22, 59), True),
    (datetime(2026, 12, 13, 23, 1), False),    # window closed
    (datetime(2026, 12, 12, 19, 30), False),   # Saturday
])
def test_week_review_timing(now, due):
    assert push.recap_due(now, profile_mod.validate({}), None) is due
    assert push.recap_due(now, profile_mod.validate({"recap": False}), None) is False


def test_week_review_is_kept_sent_once_and_survives_a_failing_coach(phone, monkeypatch):
    from tip.web import recap

    built = {"week": 18, "push": "9 of 11 sessions, 7.9 of 8.6 h.", "week_start": "2026-12-07"}
    monkeypatch.setattr(recap, "build", lambda start, today: dict(built))
    syncs = []

    def broken(question):
        raise RuntimeError("API down")

    at = datetime(2026, 12, 13, 19, 5)
    assert push.check_recap(PUBLIC, lambda: syncs.append(1), ask=broken, now=at)
    assert not push.check_recap(PUBLIC, lambda: syncs.append(1), ask=broken, now=at + timedelta(minutes=5))
    assert phone == [("Week 18 review", "9 of 11 sessions, 7.9 of 8.6 h.")] and syncs == [1]
    kept = recap.stored(date(2026, 12, 7))
    assert kept.get("coach") is None and kept["push"] == built["push"]


def test_week_review_keeps_the_coachs_paragraph(phone, monkeypatch):
    from tip.web import recap

    monkeypatch.setattr(recap, "build", lambda start, today: {"week": 18, "push": "x", "week_start": "2026-12-07"})
    push.check_recap(PUBLIC, lambda: None, ask=lambda q: "**Good week.** Keep the long ride.",
                     now=datetime(2026, 12, 13, 19, 5))
    assert recap.stored(date(2026, 12, 7))["coach"] == "Good week. Keep the long ride."
