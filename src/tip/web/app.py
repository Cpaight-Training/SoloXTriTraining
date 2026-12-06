"""The API and the phone page.

    GET  /                 the page (sign-in required)
    GET  /api/today        dashboard numbers
    POST /api/chat         ask the coach; answers stream back as server-sent events
    POST /api/reset        start a new conversation
    GET  /api/profile      goals and reminder settings, plus the push key
    POST /api/profile      save them (rebuilds the warehouse)
    POST /api/push/subscribe, /api/push/unsubscribe, /api/push/test
    GET  /api/notes        the coach's notes about the athlete
    POST /api/notes        save one (the athlete confirming a coach proposal)
    POST /api/notes/remove delete one
    POST /api/lifts/undo   remove a lift entry (logged in chat or on the workout screen)
    GET  /api/calendar     the plan by day, what was done, and the lift days
    GET  /api/workout      one split day's exercises, targets and draft
    POST /api/workout/draft, /api/workout/discard, /api/workout/finish
    GET  /api/recap        the week review (Sunday evening through Wednesday)
    GET  /sw.js            the service worker that shows notifications
    GET  /api/health       liveness, for the host's health check (no data)
    GET  /login, /auth/callback, POST /logout    Google sign-in

Run with `uvicorn --factory tip.web.app:create_app`.
"""

import asyncio
import json
import logging
import threading
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import anthropic
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from tip import config, lifts, notes, refresh
from tip import profile as profile_mod
from tip.web import push, recap, schedule, scheduler, today
from tip.web.settings import Settings, load

log = logging.getLogger("tip.web")

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_QUESTION_CHARS = 2000
CONVERSATION_TTL = timedelta(hours=12)
MAX_CONVERSATIONS = 20
STALE_AFTER = timedelta(minutes=30)
# Opening the app starts a sync in the background when the data is older than
# this, so numbers that reached Garmin since the hourly sync show up at once.
OPEN_SYNC_AFTER = timedelta(minutes=10)

STEP_TEXT = {
    "get_status": "Checking today's readiness and plan",
    "run_sql": "Looking through your training history",
    "propose_note": "Writing a note for you to save",
    "log_lifts": "Logging your lifts",
    "lift_targets": "Working out your next weights",
}

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self' https://accounts.google.com"
)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    conversation_id: str | None = Field(default=None, max_length=64)


class ResetIn(BaseModel):
    conversation_id: str | None = Field(default=None, max_length=64)


# ---------- conversations and the daily cap ----------


@dataclass
class Conversation:
    coach: object
    last_used: datetime = field(default_factory=datetime.now)
    lock: threading.Lock = field(default_factory=threading.Lock)


class Conversations:
    def __init__(self, make_coach):
        self._make_coach = make_coach
        self._items: dict[str, Conversation] = {}
        self._lock = threading.Lock()

    def get_or_create(self, conversation_id: str | None) -> tuple[str, Conversation]:
        with self._lock:
            now = datetime.now()
            for key in [k for k, c in self._items.items() if now - c.last_used > CONVERSATION_TTL]:
                del self._items[key]
            if conversation_id in self._items:
                conv = self._items[conversation_id]
            else:
                if len(self._items) >= MAX_CONVERSATIONS:
                    oldest = min(self._items, key=lambda k: self._items[k].last_used)
                    del self._items[oldest]
                conversation_id = uuid.uuid4().hex
                conv = Conversation(coach=self._make_coach())
                self._items[conversation_id] = conv
            conv.last_used = now
            return conversation_id, conv

    def drop(self, conversation_id: str | None) -> None:
        with self._lock:
            self._items.pop(conversation_id or "", None)


class DailyCap:
    """Questions per calendar day; a guard against a runaway API bill."""

    def __init__(self, limit: int):
        self.limit = limit
        self._day: date | None = None
        self._count = 0
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            today_ = date.today()
            if self._day != today_:
                self._day, self._count = today_, 0
            if self._count >= self.limit:
                return False
            self._count += 1
            return True

    def refund(self) -> None:
        """Give a question back when it failed before the coach could answer."""
        with self._lock:
            self._count = max(0, self._count - 1)


# ---------- the app ----------


def create_app(settings: Settings | None = None, make_coach=None) -> FastAPI:
    settings = settings or load()
    if make_coach is None:
        from tip.coach import Coach

        make_coach = Coach

    stop = threading.Event()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        scheduler.start(settings.sync_interval_minutes, stop)
        if settings.sync_interval_minutes > 0:
            push.start(settings.public_url, lambda: scheduler.run_once(), stop)
        yield
        stop.set()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie="tip_session",
        max_age=30 * 24 * 3600,
        same_site="lax",
        https_only=settings.secure_cookies,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/static/") or request.url.path == "/":
            # Revalidate every time, so a deploy shows up without a hard refresh.
            response.headers["Cache-Control"] = "no-cache"
        if settings.secure_cookies:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    conversations = Conversations(make_coach)
    cap = DailyCap(settings.daily_question_limit)

    oauth = OAuth()
    if not settings.dev:
        oauth.register(
            name="google",
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            client_kwargs={"scope": "openid email"},
        )

    def current_user(request: Request) -> str | None:
        if settings.dev:
            return "local-dev"
        return request.session.get("user")

    def require_user(request: Request) -> str:
        user = current_user(request)
        if user is None:
            raise HTTPException(status_code=401, detail="Sign in first.")
        return user

    def require_same_origin(request: Request) -> None:
        """Refuse state-changing requests that do not come from this app's page."""
        origin = request.headers.get("origin")
        allowed = {settings.public_url}
        if settings.dev:
            allowed |= {"http://127.0.0.1:8080", "http://localhost:8080"}
        if origin not in allowed:
            raise HTTPException(status_code=403, detail="Cross-site request refused.")

    # ----- sign-in -----

    @app.get("/login")
    async def login(request: Request):
        if settings.dev:
            return RedirectResponse("/")
        return await oauth.google.authorize_redirect(
            request, f"{settings.public_url}/auth/callback", prompt="select_account"
        )

    @app.get("/auth/callback")
    async def auth_callback(request: Request):
        if settings.dev:
            return RedirectResponse("/")
        try:
            token = await oauth.google.authorize_access_token(request)
        except OAuthError as exc:
            # Google's error code and description only; they hold no secrets.
            log.warning("sign-in failed: %s (%s)", exc.error, exc.description)
            return HTMLResponse("Sign-in failed. <a href='/login'>Try again</a>.", status_code=400)
        info = token.get("userinfo") or {}
        email = (info.get("email") or "").lower()
        request.session.clear()  # a fresh session after every sign-in
        if not info.get("email_verified") or email not in settings.allowed_emails:
            log.warning("sign-in refused for an account that is not allowed")
            return HTMLResponse("This Google account is not allowed to use this app.", status_code=403)
        request.session["user"] = email
        return RedirectResponse("/")

    @app.post("/logout")
    async def logout(request: Request, _=Depends(require_same_origin)):
        request.session.clear()
        return JSONResponse({"ok": True})

    # ----- page -----

    @app.get("/")
    async def index(request: Request):
        if current_user(request) is None:
            return RedirectResponse("/login")
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/manifest.webmanifest")
    async def manifest():
        return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    # ----- API -----

    @app.get("/api/health")
    async def health():
        return {"ok": True}

    @app.get("/api/today")
    async def api_today(_user: str = Depends(require_user)):
        if not config.DB_PATH.exists():
            return JSONResponse(
                {"detail": "Your data is still being pulled from Garmin for the first time."},
                status_code=503,
            )
        last = refresh.last_sync()
        running = scheduler.is_running()
        if settings.sync_interval_minutes > 0 and not running and (
            last is None or datetime.now() - last > OPEN_SYNC_AFTER
        ):
            threading.Thread(target=scheduler.run_once, name="tip-sync-on-open", daemon=True).start()
            running = True
        data = await asyncio.to_thread(today.snapshot)
        data["sync"] = {
            "last": last.isoformat(timespec="minutes") if last else None,
            "running": running,
        }
        return data

    @app.get("/sw.js")
    async def service_worker():
        # Served from the root so it can show notifications for the whole app.
        return FileResponse(
            STATIC_DIR / "sw.js",
            media_type="text/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/api/profile")
    async def api_profile(_user: str = Depends(require_user)):
        p = profile_mod.load()
        return {
            "profile": p.to_json(),
            "push_public_key": await asyncio.to_thread(push.public_key),
            "phones_subscribed": len(push.subscriptions()),
        }

    @app.post("/api/profile")
    async def api_profile_save(request: Request, _user: str = Depends(require_user), _=Depends(require_same_origin)):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise profile_mod.ProfileError("Expected the settings as an object.")
            p = profile_mod.validate(body)
        except (profile_mod.ProfileError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        profile_mod.save(p)
        if config.DB_PATH.exists():
            await asyncio.to_thread(scheduler.rebuild)
        return {"ok": True, "profile": p.to_json()}

    @app.post("/api/push/subscribe")
    async def api_push_subscribe(request: Request, _user: str = Depends(require_user), _=Depends(require_same_origin)):
        try:
            body = await request.json()
            push.subscribe(body if isinstance(body, dict) else {})
        except (push.SubscriptionError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"ok": True, "phones_subscribed": len(push.subscriptions())}

    @app.post("/api/push/unsubscribe")
    async def api_push_unsubscribe(request: Request, _user: str = Depends(require_user), _=Depends(require_same_origin)):
        body = await request.json()
        endpoint = body.get("endpoint") if isinstance(body, dict) else None
        if isinstance(endpoint, str):
            push.unsubscribe(endpoint)
        return {"ok": True, "phones_subscribed": len(push.subscriptions())}

    @app.post("/api/push/test")
    async def api_push_test(_user: str = Depends(require_user), _=Depends(require_same_origin)):
        sent = await asyncio.to_thread(
            push.send, "Tri-Trainer", "Notifications are working. Weigh-in reminders will look like this.",
            settings.public_url,
        )
        return {"ok": sent > 0, "sent": sent}

    @app.get("/api/notes")
    async def api_notes(_user: str = Depends(require_user)):
        return {"notes": notes.load()}

    async def _note_text(request: Request):
        body = await request.json()
        return body.get("note") if isinstance(body, dict) else None

    @app.post("/api/notes")
    async def api_notes_add(request: Request, _user: str = Depends(require_user), _=Depends(require_same_origin)):
        try:
            return {"notes": notes.add(await _note_text(request))}
        except (notes.NoteError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.post("/api/notes/remove")
    async def api_notes_remove(request: Request, _user: str = Depends(require_user), _=Depends(require_same_origin)):
        try:
            return {"notes": notes.remove(await _note_text(request))}
        except (notes.NoteError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.post("/api/lifts/undo")
    async def api_lifts_undo(request: Request, _user: str = Depends(require_user), _=Depends(require_same_origin)):
        body = await request.json()
        entry_id = body.get("id") if isinstance(body, dict) else None
        if not isinstance(entry_id, str) or not lifts.undo(entry_id):
            raise HTTPException(status_code=404, detail="That entry is already gone.")
        return {"ok": True}

    def _date_param(value: str | None, default: date) -> date:
        if not value:
            return default
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise HTTPException(status_code=422, detail=f"{value!r} isn't a date.") from None

    @app.get("/api/calendar")
    async def api_calendar(start: str | None = None, end: str | None = None,
                           _user: str = Depends(require_user)):
        first = _date_param(start, date.today().replace(day=1))
        last = _date_param(end, first + timedelta(days=41))
        try:
            return await asyncio.to_thread(schedule.calendar, first, last)
        except schedule.ScheduleError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.get("/api/recap")
    async def api_recap(_user: str = Depends(require_user)):
        return {"recap": await asyncio.to_thread(recap.latest)}

    @app.get("/api/workout")
    async def api_workout(date_: str | None = Query(None, alias="date"), day: str | None = None,
                          _user: str = Depends(require_user)):
        on = _date_param(date_, date.today())
        try:
            return await asyncio.to_thread(schedule.workout, on, day)
        except (schedule.ScheduleError, lifts.LiftError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    async def _workout_body(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(status_code=422, detail="Expected JSON.") from None
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="Expected the workout as an object.")
        return body

    @app.post("/api/workout/draft")
    async def api_workout_draft(request: Request, _user: str = Depends(require_user),
                                _=Depends(require_same_origin)):
        body = await _workout_body(request)
        try:
            draft = await asyncio.to_thread(schedule.save_draft, body)
        except schedule.ScheduleError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"ok": True, "saved_at": draft["saved_at"]}

    @app.post("/api/workout/discard")
    async def api_workout_discard(_user: str = Depends(require_user), _=Depends(require_same_origin)):
        await asyncio.to_thread(schedule.discard_draft)
        return {"ok": True}

    @app.post("/api/workout/finish")
    async def api_workout_finish(request: Request, _user: str = Depends(require_user),
                                 _=Depends(require_same_origin)):
        body = await _workout_body(request)
        try:
            return await asyncio.to_thread(schedule.finish, body)
        except (schedule.ScheduleError, lifts.LiftError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.post("/api/reset")
    async def api_reset(body: ResetIn, _user: str = Depends(require_user), _=Depends(require_same_origin)):
        conversations.drop(body.conversation_id)
        return {"ok": True}

    @app.post("/api/chat")
    async def api_chat(body: ChatIn, _user: str = Depends(require_user), _=Depends(require_same_origin)):
        if not config.DB_PATH.exists():
            raise HTTPException(status_code=503, detail="Your data is still being pulled from Garmin.")
        if not cap.take():
            raise HTTPException(
                status_code=429,
                detail=f"That's {settings.daily_question_limit} questions today, the daily limit. It resets at midnight.",
            )
        conversation_id, conv = conversations.get_or_create(body.conversation_id)
        if not conv.lock.acquire(blocking=False):
            cap.refund()
            raise HTTPException(status_code=409, detail="Still answering your last question.")

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()

        def emit(event: dict | None) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, event)

        def work() -> None:
            from tip.coach import explain_api_error

            try:
                emit({"type": "start", "conversation_id": conversation_id})
                last = refresh.last_sync()
                if settings.sync_interval_minutes > 0 and (
                    last is None or datetime.now() - last > STALE_AFTER
                ):
                    emit({"type": "status", "text": "Checking Garmin for new data"})
                    scheduler.run_once()
                started = time.monotonic()
                reply = conv.coach.ask(
                    body.message,
                    on_step=lambda name, _input: emit(
                        {"type": "status", "text": STEP_TEXT.get(name, "Looking that up")}
                    ),
                )
                emit(
                    {
                        "type": "answer",
                        "text": reply.text,
                        "lookups": len(reply.tool_calls),
                        "seconds": round(time.monotonic() - started, 1),
                        "cost_usd": round(reply.cost_usd, 4),
                        "proposed_notes": reply.proposed_notes,
                        "logged_lifts": reply.logged_lifts,
                    }
                )
            except anthropic.AnthropicError as exc:
                cap.refund()
                emit({"type": "error", "text": explain_api_error(exc)})
            except Exception:
                cap.refund()
                log.exception("chat failed")
                emit({"type": "error", "text": "Something went wrong on the server. Try again."})
            finally:
                conv.lock.release()
                emit(None)

        loop.run_in_executor(None, work)

        async def events():
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield f"data: {json.dumps(event)}\n\n"

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    return app
