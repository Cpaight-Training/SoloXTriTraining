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


def signed_in_client(settings=None):
    """A client whose session holds an allowed user, via a test-only route."""
    settings = settings or make_settings()
    app = web_app.create_app(settings, make_coach=FakeCoach)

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
