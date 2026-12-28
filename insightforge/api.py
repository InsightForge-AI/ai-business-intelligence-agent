"""HTTP API and web page."""

import io
import json
import zipfile
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, analytics, periods, report
from .accounts import GUEST_HOURS, SESSION_DAYS, AccountError, Accounts, RateLimiter, User
from .agent import Agent
from .config import Settings
from .ingest import IngestError
from .schema import default_agg
from .store import QuotaError, Store
from .tools import Workspace

HERE = Path(__file__).parent
SAMPLES = HERE / "samples"
COOKIE = "insightforge_session"
DAY = 86_400


class Question(BaseModel):
    question: str = Field(min_length=2, max_length=500)


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class NewPassword(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class Confirmation(BaseModel):
    password: str = Field("", max_length=200)


class Saved(BaseModel):
    saved: bool


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    store = Store(settings.data_dir, settings.max_files, settings.max_storage_mb)
    accounts = Accounts(store.db)
    agent = Agent(settings)
    limits = RateLimiter()
    app = FastAPI(title="InsightForge", version=__version__)
    app.state.accounts = accounts

    def visitor(request: Request) -> str:
        """The visitor's address. Forwarded addresses count only when a known proxy added them."""
        forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if settings.proxy_hops and len(forwarded) >= settings.proxy_hops:
            return forwarded[-settings.proxy_hops]
        return request.client.host if request.client else "unknown"

    def limit(key: str, count: int, seconds: int, message: str) -> None:
        if not limits.allow(key, count, seconds):
            raise HTTPException(429, message)

    def is_https(request: Request) -> bool:
        proto = request.headers.get("x-forwarded-proto") if settings.proxy_hops else None
        return (proto or request.url.scheme).split(",")[0].strip() == "https"

    def sign_in(request: Request, response: Response, user: User) -> dict:
        accounts.end_session(request.cookies.get(COOKIE))
        age = GUEST_HOURS * 3600 if user.is_guest else SESSION_DAYS * DAY
        response.set_cookie(
            COOKIE, accounts.start_session(user), max_age=age, httponly=True, samesite="lax", secure=is_https(request)
        )
        return profile(user)

    def profile(user: User) -> dict:
        return {"email": user.email, "is_guest": user.is_guest}

    def current(request: Request) -> User:
        user = accounts.user_for(request.cookies.get(COOKIE))
        if user is None:
            raise HTTPException(401, "Sign in to continue.")
        return user

    def member(user: Annotated[User, Depends(current)]) -> User:
        if user.is_guest:
            raise HTTPException(403, "Create a free account to use your own files.")
        return user

    Current = Annotated[User, Depends(current)]
    Member = Annotated[User, Depends(member)]

    def workspace(user: User) -> Workspace:
        return Workspace(store.all(user.id), agent.look)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.method in ("POST", "PATCH", "DELETE", "PUT"):
            # Browsers always send Origin on these. A different site must not act for a signed-in user.
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse({"detail": "Requests from other sites are not allowed."}, 403)
            length = request.headers.get("content-length", "0")
            if "transfer-encoding" in request.headers or not length.isdigit():
                return JSONResponse({"detail": "The request needs a content length."}, 411)
            if int(length) > (settings.max_upload_mb + 1) * 1024 * 1024:
                return JSONResponse({"detail": f"The file is larger than {settings.max_upload_mb} MB."}, 413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path != "/docs":  # the API docs page loads its script from a CDN
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            )
        return response

    @app.exception_handler(AccountError)
    @app.exception_handler(IngestError)
    @app.exception_handler(QuotaError)
    async def explain(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 422)

    # Accounts

    @app.get("/api/health")
    def health() -> dict:
        llm = settings.mode != "rules" and agent.llm.available()
        remote = llm and settings.llm_provider != "ollama"
        return {
            "status": "ok",
            "version": __version__,
            "model": settings.llm_model if llm else None,
            "vision": agent.llm.can_see(),
            # Shown in the page, so people know when their data leaves this server.
            "sends_data_to": urlsplit(settings.llm_url).hostname if remote else None,
            "signups": settings.signups,
        }

    @app.post("/api/register", status_code=201)
    def register(body: Credentials, request: Request, response: Response) -> dict:
        if not settings.signups:
            raise HTTPException(403, "New accounts are closed on this server.")
        limit(f"register:{visitor(request)}", 10, 3600, "Too many new accounts from here. Try again in an hour.")
        return sign_in(request, response, accounts.register(body.email, body.password))

    @app.post("/api/login")
    def login(body: Credentials, request: Request, response: Response) -> dict:
        wait = "Too many attempts. Wait 15 minutes and try again."
        limit(f"login-ip:{visitor(request)}", 30, 900, wait)
        limit(f"login:{body.email.strip().lower()}", 10, 900, wait)
        return sign_in(request, response, accounts.login(body.email, body.password))

    @app.post("/api/guest", status_code=201)
    def guest(request: Request, response: Response) -> dict:
        """A private, temporary copy of the sample data. Deleted after a day."""
        limit(f"guest:{visitor(request)}", 10, 3600, "Too many demos started from here. Try again in an hour.")
        for user_id in accounts.expired_guests():
            store.delete_user(user_id)
        user = accounts.guest()
        add_samples(user)
        return sign_in(request, response, user)

    @app.post("/api/logout", status_code=204)
    def logout(request: Request, response: Response) -> None:
        accounts.end_session(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE)

    @app.get("/api/me")
    def me(user: Current) -> dict:
        return profile(user)

    @app.post("/api/account/password")
    def change_password(body: NewPassword, user: Member, request: Request, response: Response) -> dict:
        confirm(user, body.current)
        accounts.set_password(user.id, body.new)
        return sign_in(request, response, user)

    @app.post("/api/account/delete", status_code=204)
    def delete_account(body: Confirmation, user: Current, response: Response) -> None:
        if not user.is_guest:
            confirm(user, body.password)
        store.delete_user(user.id)
        response.delete_cookie(COOKIE)

    def confirm(user: User, password: str) -> None:
        limit(f"login:{user.email}", 10, 900, "Too many attempts. Wait 15 minutes and try again.")
        try:
            accounts.login(user.email, password)
        except AccountError as exc:
            raise AccountError("Your current password is wrong.") from exc

    @app.get("/api/account/export")
    def export(user: Member) -> Response:
        """Everything we hold about this user: their original files and all their answers."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for number, source in enumerate(store.all(user.id), 1):
                archive.write(source.path, f"files/{number:02d}-{source.name}")
            runs = store.full_runs(user.id)
            archive.writestr("history.json", json.dumps(runs, indent=2, ensure_ascii=False))
            archive.writestr("history.md", report.to_markdown(runs, "InsightForge history"))
        return download(buffer.getvalue(), "insightforge-export.zip", "application/zip")

    # Files

    def add_samples(user: User) -> None:
        existing = {s.name for s in store.all(user.id)}
        for path in sorted(SAMPLES.iterdir()):
            if path.name not in existing:
                store.add(user.id, path.name, path.read_bytes())

    @app.get("/api/files")
    def list_files(user: Current) -> list[dict]:
        return [s.summary() for s in store.all(user.id)]

    @app.post("/api/files", status_code=201)
    def upload(file: UploadFile, user: Member) -> dict:
        limit(f"upload:{user.id}", 60, 3600, "Too many uploads. Try again in an hour.")
        most = settings.max_upload_mb * 1024 * 1024
        content = file.file.read(most + 1)
        if len(content) > most:
            raise HTTPException(413, f"The file is larger than {settings.max_upload_mb} MB.")
        return store.add(user.id, file.filename or "upload", content).summary()

    @app.post("/api/samples", status_code=201)
    def load_samples(user: Current) -> list[dict]:
        limit(f"samples:{user.id}", 10, 3600, "Too many requests. Try again in an hour.")
        add_samples(user)
        return list_files(user)

    @app.delete("/api/files/{file_id}", status_code=204)
    def delete_file(file_id: str, user: Current) -> None:
        if not store.delete(user.id, file_id):
            raise HTTPException(404, "File not found.")

    @app.get("/api/overview")
    def overview(user: Current) -> dict:
        return build_overview(workspace(user))

    # Questions and history

    @app.post("/api/ask")
    def ask(body: Question, user: Current) -> dict:
        daily = settings.guest_questions_per_day if user.is_guest else settings.questions_per_day
        limit(f"ask:{user.id}", daily, DAY, f"You have reached today's limit of {daily} questions.")
        question = body.question.strip()
        result = agent.ask(question, workspace(user))
        return found(user, store.save_run(user.id, question, result))

    def found(user: User, run_id: str) -> dict:
        runs = store.full_runs(user.id, run_id)
        if not runs:
            raise HTTPException(404, "Answer not found.")
        return runs[0]

    @app.get("/api/runs")
    def runs(user: Current, search: str = "", saved: bool = False, offset: int = 0) -> list[dict]:
        return store.runs(user.id, search[:200], saved, offset=max(0, offset))

    @app.get("/api/runs/{run_id}")
    def one_run(run_id: str, user: Current) -> dict:
        return found(user, run_id)

    @app.patch("/api/runs/{run_id}", status_code=204)
    def save_run(run_id: str, body: Saved, user: Current) -> None:
        if not store.mark_saved(user.id, run_id, body.saved):
            raise HTTPException(404, "Answer not found.")

    @app.delete("/api/runs/{run_id}", status_code=204)
    def delete_run(run_id: str, user: Current) -> None:
        if not store.delete_runs(user.id, run_id):
            raise HTTPException(404, "Answer not found.")

    @app.delete("/api/runs")
    def clear_history(user: Current) -> dict:
        return {"deleted": store.delete_runs(user.id)}

    @app.get("/api/runs/{run_id}/report")
    def one_report(run_id: str, user: Current) -> Response:
        text = report.to_markdown([found(user, run_id)])
        return download(text.encode(), "insightforge-answer.md", "text/markdown")

    @app.get("/api/report")
    def saved_report(user: Current) -> Response:
        """One report made of every saved answer."""
        chosen = store.full_runs(user.id, saved=True)
        if not chosen:
            raise HTTPException(404, "Save an answer first, then download the report.")
        return download(report.to_markdown(chosen[::-1]).encode(), "insightforge-report.md", "text/markdown")

    def download(content: bytes, name: str, kind: str) -> Response:
        return Response(content, media_type=kind, headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/robots.txt", include_in_schema=False)
    def robots() -> PlainTextResponse:
        return PlainTextResponse("User-agent: *\nDisallow: /api/\n")

    app.mount("/", StaticFiles(directory=HERE / "static", html=True), name="web")
    return app


def build_overview(ws: Workspace) -> dict:
    """Headline tiles for the last complete month, and the monthly trend."""
    dated = [s for s in ws.tables if s.schema.date and s.schema.measures]
    out: dict = {"tiles": [], "trend": None, "suggestions": []}
    if dated:
        source = max(dated, key=lambda s: len(s.table))
        dates = source.table[source.schema.date].dropna()
        month = dates.max().to_period("M")
        if dates.max().date() < month.end_time.date() and month.start_time > dates.min():
            month -= 1
        now = periods.from_pandas(month)
        before = now.previous()
        primary = source.schema.primary
        for measure in [primary, *[m for m in source.schema.measures if m != primary]][:4]:
            agg = default_agg(measure)
            current, last = (
                analytics.value_of(source.table[p.mask(source.table[source.schema.date])], measure, agg)
                for p in (now, before)
            )
            out["tiles"].append({
                "label": measure if agg == "sum" else f"average {measure}", "value": analytics.num(current),
                "change_pct": analytics.pct(current - last, last), "period": now.label, "versus": before.label,
            })  # fmt: skip
        out["trend"] = ws.call("query_data", {"measure": primary, "group_by": "month"})["chart"]
        series = analytics.aggregate(source.table, source.schema, primary, "sum", "month")["groups"]
        moves = [(b["value"] - a["value"], b["group"]) for a, b in zip(series, series[1:], strict=False)
                 if b["group"] <= now.label]  # fmt: skip
        if moves and min(moves)[0] < 0:
            out["suggestions"].append(f"Why did {primary} drop in {min(moves)[1]}?")
        if source.schema.dimensions:
            out["suggestions"].append(f"Which {source.schema.dimensions[0]} has the highest {primary}?")
    if ws.reviews:
        out["suggestions"].append("What do customers complain about most?")
    if dated:
        out["suggestions"].append(f"Forecast {primary} for the next 4 weeks")
        out["suggestions"].append(f"Were there any unusual weeks in {primary}?")
    if ws.images and ws.look:
        out["suggestions"].append(f"What does the image {ws.images[0].name} show?")
    return out
