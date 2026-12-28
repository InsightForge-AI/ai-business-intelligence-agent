"""HTTP API and web page."""

from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, analytics, periods
from .agent import Agent
from .config import Settings
from .ingest import IngestError
from .schema import default_agg
from .store import Store
from .tools import Workspace

HERE = Path(__file__).parent
SAMPLES = HERE / "samples"


class Question(BaseModel):
    question: str = Field(min_length=2, max_length=500)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    store = Store(settings.data_dir)
    agent = Agent(settings)
    app = FastAPI(title="InsightForge", version=__version__)

    @app.get("/api/health")
    def health() -> dict:
        llm = settings.mode != "rules" and agent.llm.available()
        return {"status": "ok", "version": __version__, "llm_available": llm,
                "model": settings.llm_model if llm else None}  # fmt: skip

    @app.get("/api/files")
    def list_files() -> list[dict]:
        return [s.summary() for s in store.all()]

    @app.post("/api/files", status_code=201)
    def upload(file: UploadFile) -> dict:
        limit = settings.max_upload_mb * 1024 * 1024
        content = file.file.read(limit + 1)
        if len(content) > limit:
            raise HTTPException(413, f"The file is larger than {settings.max_upload_mb} MB.")
        try:
            return store.add(file.filename or "upload", content).summary()
        except IngestError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/samples", status_code=201)
    def load_samples() -> list[dict]:
        existing = {s.name for s in store.all()}
        for path in sorted(SAMPLES.iterdir()):
            if path.name in existing:
                continue
            try:
                store.add(path.name, path.read_bytes())
            except IngestError:
                continue  # The sample image needs the optional OCR package.
        return list_files()

    @app.delete("/api/files/{file_id}", status_code=204)
    def delete(file_id: str) -> None:
        if not store.delete(file_id):
            raise HTTPException(404, "File not found.")

    @app.get("/api/overview")
    def overview() -> dict:
        return build_overview(Workspace(store.all()))

    @app.post("/api/ask")
    def ask(body: Question) -> dict:
        result = agent.ask(body.question.strip(), Workspace(store.all()))
        return {"id": store.save_run(body.question.strip(), result), **result}

    @app.get("/api/runs")
    def runs() -> list[dict]:
        return store.runs()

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
        out["suggestions"].append(f"Were there any unusual weeks in {primary}?")
    if ws.documents:
        out["suggestions"].append("What is the refund policy?")
    return out
