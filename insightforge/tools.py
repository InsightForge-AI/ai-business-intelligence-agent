"""The tools the agent can call. Each validates its input and returns plain data plus an optional chart."""

from collections.abc import Callable
from dataclasses import dataclass
from difflib import get_close_matches
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, Field, ValidationError, field_validator

from . import analytics, forecast, periods, reviews
from .llm import LLMError
from .schema import default_agg, norm, synonyms_of
from .store import Source


class ToolError(ValueError):
    """The call cannot be answered. The message tells the agent how to correct it."""


Filters = dict[str, str | int | float | list[str]]


class _Args(BaseModel):
    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_missing(cls, value: Any) -> Any:
        # Small models often send "" or "null" instead of leaving an argument out.
        return None if isinstance(value, str) and value.strip().lower() in ("", "null", "none") else value


class QueryArgs(_Args):
    measure: str | None = Field(None, description="Numeric column, or 'profit margin'.")
    agg: Literal["sum", "mean", "min", "max", "count", "median"] | None = Field(
        None, description="Default suits the measure."
    )
    group_by: str | None = Field(None, description="A column, or day, week, month, quarter, year.")
    filters: Filters | None = Field(None, description='Exact values, e.g. {"region": "West"}')
    period: str | None = Field(None, description="2025-03, 2025-Q1, 2025 or 2025-03-01..2025-03-15")
    order: Literal["highest", "lowest"] | None = Field(None, description="Which groups come first.")
    percent_of: str | None = Field(None, description="Only for ratios: the column to divide by. Leave out otherwise.")


class CompareArgs(_Args):
    period: str = Field(description="The later period, the one being explained, e.g. 2025-03")
    compare_to: str | None = Field(None, description="The earlier period. Default: the one just before.")
    measure: str | None = Field(None, description="Numeric column. Default: main sales measure.")
    filters: Filters | None = None


class AnomalyArgs(_Args):
    measure: str | None = None
    grain: Literal["day", "week", "month"] | None = Field(None, description="Default: week")
    filters: Filters | None = None


class ForecastArgs(_Args):
    measure: str | None = None
    grain: Literal["day", "week", "month"] | None = Field(None, description="Time step. Default: week")
    steps: int | None = Field(None, ge=1, le=12, description="How many steps ahead. Default: 4")
    filters: Filters | None = None


class ImageArgs(_Args):
    question: str = Field(description="What to find out from the image")
    file: str | None = Field(None, description="Image file name")


class ReviewArgs(_Args):
    filters: Filters | None = Field(None, description='e.g. {"product": "Kettle"}')
    period: str | None = None


class SearchArgs(_Args):
    query: str = Field(description="Words to look for")
    period: str | None = None
    filters: Filters | None = None


def _name_weeks(rows: list[dict], grain: str) -> list[dict]:
    """Say what a week's date means, because models otherwise take it for the last day."""
    return [{**r, "period": f"week starting {r['period']}"} for r in rows] if grain == "week" else rows


@dataclass
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    run: Callable[["Workspace", Any], dict]

    def spec(self) -> dict:
        parameters = self.args.model_json_schema()
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": _plain(parameters)}}  # fmt: skip


def _plain(node: Any) -> Any:
    """Simplify the JSON schema: small models handle 'type: string' better than 'anyOf string/null'."""
    if isinstance(node, list):
        return [_plain(n) for n in node]
    if not isinstance(node, dict):
        return node
    if "anyOf" in node:
        options = [o for o in node["anyOf"] if o.get("type") != "null"]
        node = {**{k: v for k, v in node.items() if k != "anyOf"}, **options[0]}
    if node.get("type") == "object" and "additionalProperties" in node:
        return {"type": "object", "description": node.get("description", "Exact column values"),
                "additionalProperties": {"type": "string"}}  # fmt: skip
    return {
        k: ({name: _plain(p) for name, p in v.items()} if k == "properties" else _plain(v))
        for k, v in node.items()
        if k not in ("title", "default")
    }


def _tidy(arguments: dict, args: type[BaseModel]) -> dict:
    """Repair two harmless habits of language models: a period inside filters, and filters like 'all'."""
    filters = arguments.get("filters")
    if not isinstance(filters, dict):
        return arguments
    kept, moved = {}, {}
    for name, value in filters.items():
        if norm(name) in ("period", "date", "month", "quarter", "year") and "period" in args.model_fields:
            try:
                moved["period"] = periods.parse(value).label
                continue
            except ValueError:
                pass
        if norm(value) not in ("all", "any", "", "none", "null"):
            kept[name] = value
    return {**moved, **arguments, "filters": kept}


class Workspace:
    """The user's files, with forgiving lookup of columns, values and measures."""

    def __init__(self, sources: list[Source], look: Callable[[Path, str], str] | None = None):
        self.sources = sources
        self.look = look  # asks a vision model about an image, when one is available
        self.images = [s for s in sources if s.kind == "image"]
        self.tables = [s for s in sources if s.kind == "table"]
        self.reviews = [s for s in sources if s.kind == "reviews"]
        self.documents = [s for s in sources if s.kind in ("document", "image") and any(s.pages)]

    def tools(self) -> dict[str, Tool]:
        """Only the tools that can work with these files."""
        if self.images and self.look:
            return TOOLS
        return {name: tool for name, tool in TOOLS.items() if name != "look_at_image"}

    def call(self, name: str, arguments: dict) -> dict:
        tool = self.tools().get(name)
        if tool is None:
            raise ToolError(f"There is no tool '{name}'. Available: {', '.join(self.tools())}")
        try:
            args = tool.args.model_validate(_tidy(arguments or {}, tool.args))
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:3])
            raise ToolError(f"Invalid arguments. {problems}") from exc
        return tool.run(self, args)

    @staticmethod
    def column(name: str, options: list[str]) -> str | None:
        """Match a column by name, then by synonym, then by close spelling."""
        wanted = norm(name)
        by_name = {norm(o): o for o in options}
        if wanted in by_name:
            return by_name[wanted]
        singular = wanted.removesuffix("s")
        if singular in by_name:
            return by_name[singular]
        for word in synonyms_of(singular) + synonyms_of(wanted):
            if word in by_name:
                return by_name[word]
        close = get_close_matches(wanted, by_name, n=1, cutoff=0.85)
        return by_name[close[0]] if close else None

    def pick_table(self, measure: str | None, columns: list[str], need_date: bool) -> tuple[Source, str | None]:
        """Choose the table that has the measure and every other column the call needs."""
        pool = self.tables or self.reviews
        if not pool:
            raise ToolError("There is no table of numbers uploaded, so this cannot be calculated.")
        known = sorted({m for s in self.tables + self.reviews for m in s.schema.measures})
        candidates = []
        for source in self.tables + self.reviews:
            found = self.column(measure, source.schema.measures) if measure else source.schema.primary
            if measure and not found:
                continue
            available = [*source.schema.dimensions, *(periods.GRAINS if source.schema.date else [])]
            missing = [c for c in columns if not self.column(c, available)]
            missing += ["a date column"] if need_date and not source.schema.date else []
            candidates.append((len(missing), source.kind != "table", -len(source.table), source, found, missing))
        if not candidates:
            raise ToolError(f"No numeric column matches '{measure}'. Available: {', '.join(known) or 'none'}")
        best = min(candidates, key=lambda c: c[:3])
        if best[5]:
            have = ", ".join(best[3].schema.dimensions) or "none"
            raise ToolError(f"'{best[3].name}' has no {', '.join(best[5])}. Columns to group or filter by: {have}")
        return best[3], best[4]

    def select(self, source: Source, filters: Filters | None, period: str | None, skip_unknown: bool = False):
        """Apply filters and period. Returns the rows and a readable description of what was applied."""
        df, applied = source.table, {}
        for name, wanted in (filters or {}).items():
            column = self.column(name, source.schema.dimensions)
            if not column:
                if skip_unknown:
                    continue
                raise ToolError(f"No column '{name}'. Columns to filter by: {', '.join(source.schema.dimensions)}")
            wanted_list = wanted if isinstance(wanted, list) else [wanted]
            known = {norm(v): v for v in df[column].dropna().unique()}
            picked = []
            for value in wanted_list:
                key = norm(value)
                close = get_close_matches(key, known, n=1, cutoff=0.8)
                match = key if key in known else close[0] if close else None
                if match is None:
                    options = ", ".join(str(v) for v in list(known.values())[:20])
                    raise ToolError(f"No {column} called '{value}'. Values: {options}")
                picked.append(known[match])
            df = df[df[column].isin(picked)]
            applied[column] = ", ".join(map(str, picked))
        if period:
            span = _period(period)
            if not source.schema.date:
                raise ToolError(f"'{source.name}' has no date column, so it cannot be limited to {period}.")
            dates = source.table[source.schema.date].dropna()
            df = df[span.mask(df[source.schema.date])]
            applied["period"] = span.label
            if df.empty:
                raise ToolError(
                    f"No data for {span.label}. '{source.name}' covers {dates.min():%Y-%m-%d} to {dates.max():%Y-%m-%d}."
                )
        if df.empty:
            raise ToolError("No rows match these filters.")
        return df, applied


def _period(text: str) -> periods.Period:
    try:
        return periods.parse(text)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


def query_data(ws: Workspace, args: QueryArgs) -> dict:
    if args.measure and norm(args.measure) in ("margin", "profit margin", "margin rate"):
        known = {m for s in ws.tables for m in s.schema.measures}
        if not ws.column(args.measure, list(known)):
            # Margin is not a column here, but it can be worked out.
            args = args.model_copy(update={"measure": "profit", "percent_of": "revenue"})
    needed = [*(args.filters or {}), *([args.group_by] if args.group_by else [])]
    counting = args.agg == "count" or (args.measure is None and args.agg is None)
    source, measure = ws.pick_table(args.measure, needed, bool(args.period))
    measure = None if counting else measure
    agg = "count" if counting else args.agg or default_agg(measure)
    ratio = None
    if args.percent_of and measure:
        ratio = ws.column(args.percent_of, source.schema.measures)
        if not ratio:
            raise ToolError(f"No numeric column '{args.percent_of}'. Available: {', '.join(source.schema.measures)}")
    df, applied = ws.select(source, args.filters, args.period)
    group = args.group_by and (
        args.group_by.lower() if args.group_by.lower() in periods.GRAINS and source.schema.date
        else ws.column(args.group_by, source.schema.dimensions)
    )  # fmt: skip
    data = analytics.aggregate(df, source.schema, measure, agg, group, args.order != "lowest", ratio_to=ratio)
    if ratio:
        name = f"{measure} as % of {ratio}"
    elif agg == "count":
        name = "number of rows"
    else:
        name = {"sum": f"total {measure}", "mean": f"average {measure}"}.get(agg, f"{agg} {measure}")
    data = {"file": source.name, "metric": name, "filters": applied, **data}
    if ratio:
        data["unit"] = "%"
    chart = None
    if len(data.get("groups", [])) > 1:
        chart = {
            "type": "line" if group in periods.GRAINS else "bar",
            "title": f"{name} by {group}".capitalize(),
            "subtitle": _describe(applied),
            "points": [{"label": g["group"], "value": g["value"]} for g in data["groups"]],
        }
    return {"data": data, "chart": chart}


def compare_periods(ws: Workspace, args: CompareArgs) -> dict:
    source, measure = ws.pick_table(args.measure, list(args.filters or {}), need_date=True)
    after = _period(args.period)
    before = _period(args.compare_to) if args.compare_to else after.previous()
    df, applied = ws.select(source, args.filters, None)
    dates = source.table[source.schema.date].dropna()
    for span in (before, after):
        if not span.mask(dates).any():
            raise ToolError(
                f"No data for {span.label}. '{source.name}' covers {dates.min():%Y-%m-%d} to {dates.max():%Y-%m-%d}."
            )
    agg = default_agg(measure) if measure else "count"
    dimensions = [d for d in source.schema.dimensions if d not in applied]
    data = analytics.compare(df, source.schema, measure, agg, before, after, dimensions)
    data = {"file": source.name, "metric": measure or "number of rows", "filters": applied, **data}
    chart = None
    if data.get("drivers"):
        top = data["drivers"][0]
        chart = {
            "type": "diverging",
            "title": f"Change in {data['metric']} by {top['dimension']}",
            "subtitle": f"{after.label} compared with {before.label}" + (f", {_describe(applied)}" if applied else ""),
            "points": [{"label": s["segment"], "value": s["change"]} for s in top["segments"]],
        }
    return {"data": data, "chart": chart}


def find_anomalies(ws: Workspace, args: AnomalyArgs) -> dict:
    source, measure = ws.pick_table(args.measure, list(args.filters or {}), need_date=True)
    df, applied = ws.select(source, args.filters, None)
    agg = default_agg(measure) if measure else "count"
    grain = args.grain or "week"
    data, points = analytics.anomalies(df, source.schema, measure, agg, grain)
    chart = {
        "type": "line", "title": f"{measure or 'rows'} by {grain}".capitalize(), "subtitle": _describe(applied),
        "points": points,
        "reference": {"label": "Typical", "value": data["typical_value"]},
        "marks": [a["period"] for a in data["anomalies"]],
    }  # fmt: skip
    return {
        "data": {
            "file": source.name,
            "metric": measure,
            "grain": grain,
            "filters": applied,
            **data,
            "anomalies": _name_weeks(data["anomalies"], grain),
        },
        "chart": chart,
    }


def forecast_measure(ws: Workspace, args: ForecastArgs) -> dict:
    source, measure = ws.pick_table(args.measure, list(args.filters or {}), need_date=True)
    df, applied = ws.select(source, args.filters, None)
    agg = default_agg(measure) if measure else "count"
    if agg != "sum" and measure:
        raise ToolError(
            f"Only totals can be forecast, and {measure} is an average. Try a total such as sales or units."
        )
    grain = args.grain or "week"
    series = analytics.complete_series(df, source.schema, measure, agg, grain)
    try:
        data, points = forecast.forecast(series, grain, args.steps or 4)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    metric = f"total {measure}" if measure else "number of rows"
    # One range per row: given separate low and high values, small models pair them with the wrong number.
    rows = [
        {"period": r["period"], "expected": r["expected"], "likely_range": f"{r['low']} to {r['high']}"}
        for r in data["forecast"]
    ]
    chart = {
        "type": "line",
        "title": f"{metric} by {grain}, with forecast".capitalize(),
        "subtitle": _describe(applied) or "The shaded area is where past forecasts of this kind mostly landed",
        "points": points,
    }
    return {
        "data": {
            "file": source.name,
            "metric": metric,
            "grain": grain,
            "filters": applied,
            **data,
            "forecast": _name_weeks(rows, grain),
        },
        "chart": chart,
    }


def look_at_image(ws: Workspace, args: ImageArgs) -> dict:
    names = {norm(s.name): s for s in ws.images}
    source = ws.images[-1]
    if args.file:
        close = get_close_matches(norm(args.file), names, n=1, cutoff=0.6)
        if not close:
            raise ToolError(f"No image called '{args.file}'. Images: {', '.join(s.name for s in ws.images)}")
        source = names[close[0]]
    try:
        seen = ws.look(source.path, args.question)
    except (LLMError, OSError) as exc:
        raise ToolError(f"The image could not be read: {exc}.") from exc
    if not seen:
        raise ToolError("The vision model gave no description of this image.")
    data = {"file": source.name, "seen": seen[:1500], "note": "Read by a vision model, which can misread values."}
    return {"data": data, "chart": None}


def review_themes(ws: Workspace, args: ReviewArgs) -> dict:
    if not ws.reviews:
        raise ToolError("No customer reviews are uploaded.")
    source = max(ws.reviews, key=lambda s: len(s.table))
    df, applied = ws.select(source, args.filters, args.period)
    data = {"file": source.name, "filters": applied, **reviews.summarise(df, source.schema)}
    points = [{"label": t["theme"], "value": t["negative_mentions"]} for t in data["themes"] if t["negative_mentions"]]
    chart = None
    if len(points) > 1:
        chart = {
            "type": "bar",
            "title": "What unhappy customers mention",
            "subtitle": _describe(applied),
            "points": points,
        }
    return {"data": data, "chart": chart}


def review_arguments(comparison: dict, ws: Workspace) -> dict:
    """The review_themes call that looks for the reason behind a comparison's main driver."""
    driver = comparison["main_driver"]
    focus = {driver["dimension"]: driver["segment"], **comparison["filters"]}
    if inner := driver.get("mostly_in"):
        focus[inner["dimension"]] = inner["segment"]
    source = max(ws.reviews, key=lambda s: len(s.table))
    shared = {k: v for k, v in focus.items() if ws.column(k, source.schema.dimensions)}
    args: dict = {"filters": shared} if shared else {}
    if source.schema.date:
        args["period"] = comparison["after"]["period"]
    return args


def search_text(ws: Workspace, args: SearchArgs) -> dict:
    passages = [
        {"source": doc.name, "page": number, "text": text}
        for doc in ws.documents
        for number, page in enumerate(doc.pages, 1)
        for text in reviews.split_passages(page)
    ]
    for source in ws.reviews:
        try:
            df, _ = ws.select(source, args.filters, args.period, skip_unknown=True)
        except ToolError:
            continue
        date = source.schema.date
        for _, row in df.iterrows():
            if isinstance(row[source.schema.text], str):
                when = f"{row[date]:%Y-%m-%d}" if date and pd.notna(row[date]) else None
                passages.append({"source": source.name, "date": when, "text": row[source.schema.text]})
    if not passages:
        raise ToolError("There are no documents or reviews to search.")
    matches = reviews.search(args.query, passages)
    if not matches:
        raise ToolError(f"Nothing in the documents or reviews matches '{args.query}'.")
    return {"data": {"matches": matches}, "chart": None}


def _describe(applied: dict) -> str:
    return ", ".join(f"{k}: {v}" for k, v in applied.items())


TOOLS: dict[str, Tool] = {
    tool.name: tool
    for tool in (
        Tool("query_data", "Calculate a total, average or count, overall or by group. Use for how much, top, worst, "
             "trend, share, and margin questions.", QueryArgs, query_data),
        Tool("compare_periods", "Compare two periods and find which segment drove the change. Use for why did X rise "
             "or fall, and for growth.", CompareArgs, compare_periods),
        Tool("find_anomalies", "Find unusual spikes and drops over time.", AnomalyArgs, find_anomalies),
        Tool("forecast", "Predict the coming days, weeks or months of a total, such as sales, with a likely range and "
             "how accurate it was on past data.", ForecastArgs, forecast_measure),
        Tool("look_at_image", "Look at an uploaded chart, photo or picture and describe it. For printed text such as "
             "notices, search_text is more reliable.", ImageArgs, look_at_image),
        Tool("review_themes", "Summarise customer reviews: sentiment, complaint themes and quotes. Can be limited to a "
             "product and period.", ReviewArgs, review_themes),
        Tool("search_text", "Search documents, scanned images and reviews for specific facts or wording.", SearchArgs,
             search_text),
    )
}  # fmt: skip
