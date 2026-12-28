"""Answers common business questions with no language model, using the same tools and evidence.

It keeps the product useful when no model is installed, and gives the evaluation a baseline to beat.
"""

import calendar
import re

from . import periods, schema
from .schema import default_agg, norm
from .tools import review_arguments

_MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
_MONTHS |= {name.lower(): i for i, name in enumerate(calendar.month_abbr) if name and name != "May"}

_WHY = re.compile(r"\b(why|cause[ds]?|reason|explain|driv(e|es|er|ers|ing|en)|drove|behind|what happened)\b", re.I)
_COMPARE = re.compile(r"\b(compare[ds]?|versus|vs\.?|change[ds]?|grow(th|n)?|grew|difference)\b", re.I)
_ANOMALY = re.compile(r"\b(anomal\w*|unusual|outliers?|spikes?|strange|abnormal|odd)\b", re.I)
_REVIEW = re.compile(
    r"\b(reviews?|complain\w*|sentiment|feedback|unhappy|ratings?|themes?|customers? (say|think|feel|mention|like|love|hate)\w*)\b",
    re.I,
)
_TREND = re.compile(
    r"\b(trend\w*|over time|month by month|monthly|each month|by month|weekly|by week|quarterly)\b", re.I
)
_FUTURE = re.compile(r"\b(forecast\w*|predict\w*|projection|expect(ed)?|next (day|week|month|few|\d+)\w*|will)\b", re.I)
_IMAGE = re.compile(r"\b(image|photo|picture|chart|graph|screenshot)\b", re.I)
_LOW = re.compile(r"\b(worst|lowest|least|weakest|bottom|smallest|fewest|poorest)\b", re.I)
_RANK = re.compile(r"\b(top|best|highest|most|strongest|largest|biggest|rank\w*|which|breakdown|split|per|by)\b", re.I)
_COUNT = re.compile(r"\b(how many|number of) (orders|sales|transactions|rows|reviews)\b", re.I)


def answer(question: str, run) -> str:
    ask = _Question(question, run.workspace)
    searchable = run.workspace.documents or run.workspace.reviews
    named = [s for s in run.workspace.images if set(re.findall(r"[a-z]{4,}", s.name.lower())) & set(ask.words.split())]
    if run.workspace.images and run.workspace.look and _IMAGE.search(question):
        step = run.call("look_at_image", {"question": question, "file": named[0].name if named else None})
        return f"{step['data']['seen']} [{step['id']}]" if step["ok"] else _failed(step)
    if searchable and ask.names_document:
        return _search(ask, run)
    if ask.unknown and (ask.about_numbers or ask.wants_why or ask.wants_compare):
        return f"I can't answer that: the uploaded data does not include {' or '.join(ask.unknown)}."
    for matches, handler in (
        (ask.main and ask.main.schema.date and _FUTURE.search(question), _forecast),
        (ask.wants_why, _why), (_ANOMALY.search(question), _anomaly), (ask.wants_compare, _compare),
        (ask.about_reviews, _reviews), (ask.about_numbers, _query),
    ):  # fmt: skip
        if matches:
            return handler(ask, run)
    if searchable:
        return _search(ask, run)
    return _query(ask, run)


class _Question:
    def __init__(self, text: str, workspace):
        self.text, self.ws = text, workspace
        self.words = f" {norm(text)} "
        tables = workspace.tables or workspace.reviews
        self.sources = workspace.tables + workspace.reviews
        self.main = max(tables, key=lambda s: len(s.table)) if tables else None
        self.filters = self._find_filters()
        self.periods = self._find_periods()
        self.measure, self.measure_named = self._find_measure()
        self.group = self._find_group()
        dated = bool(self.main and self.main.schema.date)
        self.wants_why = dated and bool(_WHY.search(text)) and (self.measure_named or bool(self.periods))
        self.wants_compare = dated and (bool(_COMPARE.search(text)) or len(self.periods) > 1) and bool(self.periods)
        self.about_reviews = bool(workspace.reviews and _REVIEW.search(text)) and not (
            self.measure_named and self.measure != workspace.reviews[0].schema.rating
        )
        self.names_document = any(
            set(re.findall(r"[a-z]{4,}", d.name.lower())) & set(self.words.split()) for d in workspace.documents
        )
        self.counts_rows = bool(_COUNT.search(text))
        self.about_numbers = bool(self.main) and (
            self.measure_named or self.counts_rows or bool(_RANK.search(text) and self.group)
        )
        self.unknown = self._find_unknown()

    def _find_unknown(self) -> list[str]:
        """Names in the question that appear nowhere in the data. Ignoring them would answer a different question."""
        known = set(" ".join(norm(word) for group in schema.SYNONYMS for word in group).split()) | set(_MONTHS)
        for source in self.ws.sources:
            known |= set(norm(source.name).split())
            if source.schema:
                known |= set(norm(" ".join(source.table.columns)).split())
                for column in source.schema.dimensions:
                    known |= set(norm(" ".join(map(str, source.table[column].dropna().unique()))).split())
        names = re.findall(r"(?<=[a-z,] )[A-Z][a-z]{2,}\b", self.text)
        return [n for n in names if n.lower() not in known and n.lower().removesuffix("s") not in known]

    def _has(self, phrase: str) -> bool:
        return f" {phrase} " in self.words or f" {phrase}s " in self.words

    def _find_filters(self) -> dict:
        found: dict[str, list[str]] = {}
        for source in self.sources:
            for column in source.schema.dimensions:
                for value in source.table[column].dropna().unique():
                    key = norm(value)
                    if len(key) > 1 and self._has(key) and str(value) not in found.setdefault(column, []):
                        found[column].append(str(value))
        return {c: v if len(v) > 1 else v[0] for c, v in found.items() if v}

    def _find_periods(self) -> list[str]:
        text, found = self.text, []
        for match in re.finditer(r"\b(\d{4}-\d{2}-\d{2}|\d{4}-\d{2}|\d{4}[- ]?Q[1-4])\b", text, re.I):
            found.append((match.start(), match[1]))
        last = None
        if self.main and self.main.schema.date:
            last = self.main.table[self.main.schema.date].max()
        month_names = "|".join(sorted(_MONTHS, key=len, reverse=True))
        for match in re.finditer(rf"\b({month_names})\b\.?,?(?:\s+(\d{{4}}))?", text, re.I):
            if match[1] == "may":  # the verb, not the month
                continue
            month = _MONTHS[match[1].lower()]
            year = match[2] or (last and (last.year if month <= last.month else last.year - 1))
            if year:
                found.append((match.start(), f"{year}-{month:02d}"))
        for match in re.finditer(r"\bQ([1-4])\b(?:\s+(\d{4}))?", text, re.I):
            if text[max(0, match.start() - 5) : match.start()].strip("- ").isdigit():
                continue
            if year := match[2] or (last and last.year):
                found.append((match.start(), f"{year}-Q{match[1]}"))
        if last is not None and re.search(r"\b(last|latest|this|most recent) month\b", text, re.I):
            found.append((0, f"{last:%Y-%m}"))
        if not found:
            found = [(m.start(), m[0]) for m in re.finditer(r"\b(19|20)\d{2}\b", text)]
        return list(dict.fromkeys(value for _, value in sorted(found)))

    def _find_measure(self) -> tuple[str | None, bool]:
        for source in self.sources:
            for measure in source.schema.measures:
                if self._has(norm(measure)):
                    return measure, True
        for source in self.sources:
            for measure in source.schema.measures:
                if any(self._has(word) for word in schema.synonyms_of(measure)):
                    return measure, True
        return (self.main.schema.primary if self.main else None), False

    def _find_group(self) -> str | None:
        if _TREND.search(self.text) or re.search(r"\bwhich month\b", self.text, re.I):
            return "week" if "week" in self.words else "quarter" if "quarter" in self.words else "month"
        for grain in periods.GRAINS:
            if re.search(rf"\b(which|best|worst|by|per|each)\s+(\w+\s+)?{grain}\b", self.text, re.I):
                return grain
        for source in self.sources:
            for column in source.schema.dimensions:
                if column not in self.filters and any(self._has(w) for w in schema.synonyms_of(column)):
                    return column
        return None


def _fmt(value: float | int | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:,}" if isinstance(value, int) else f"{value:,.2f}"


def _failed(step: dict) -> str:
    return f"I can't answer that from the uploaded files. {step['error']}"


def _where(filters: dict) -> str:
    parts = [f"{v}" for k, v in filters.items() if k != "period"]
    return (f" for {', '.join(parts)}" if parts else "") + (f" in {filters['period']}" if "period" in filters else "")


def _compare_text(step: dict) -> str:
    d = step["data"]
    before, after = d["before"], d["after"]
    metric = f"{'Average' if d['metric'] and default_agg(d['metric']) == 'mean' else 'Total'} {d['metric']}"
    if d["direction"] == "flat":
        return f"{metric}{_where(d['filters'])} did not change between {before['period']} and {after['period']} [{step['id']}]."
    percent = f" ({abs(d['change_pct'])}%)" if d["change_pct"] is not None else ""
    return (
        f"{metric}{_where(d['filters'])} went {d['direction']} by {_fmt(abs(d['change']))}{percent}, from "
        f"{_fmt(before['value'])} in {before['period']} to {_fmt(after['value'])} in {after['period']} [{step['id']}]."
    )


def _compare_step(ask: _Question, run) -> dict:
    args: dict = {"measure": ask.measure, "filters": ask.filters}
    if len(ask.periods) > 1:
        args["compare_to"], args["period"] = sorted(ask.periods[:2])
    elif ask.periods:
        args["period"] = ask.periods[0]
    else:
        args["period"] = _biggest_move(ask, run)
    return run.call("compare_periods", args)


def _biggest_move(ask: _Question, run) -> str:
    """When no period is named, explain the month with the largest move in the direction asked about."""
    step = run.call("query_data", {"measure": ask.measure, "group_by": "month", "filters": ask.filters})
    groups = step["data"]["groups"] if step["ok"] else []
    moves = [(b["value"] - a["value"], b["group"]) for a, b in zip(groups, groups[1:], strict=False)]
    if not moves:
        return ask.main.table[ask.main.schema.date].max().strftime("%Y-%m")
    rising = re.search(r"\b(rise|rose|increase\w*|up|grow|grew|jump\w*|higher)\b", ask.text, re.I)
    return (max if rising else min)(moves)[1]


def _compare(ask: _Question, run) -> str:
    step = _compare_step(ask, run)
    return _compare_text(step) if step["ok"] else _failed(step)


def _why(ask: _Question, run) -> str:
    step = _compare_step(ask, run)
    if not step["ok"]:
        return _failed(step)
    lines, data = [_compare_text(step)], step["data"]
    driver = data.get("main_driver")
    if not driver:
        return " ".join(lines + ["No single segment stands out as the driver."])
    text = (
        f"The biggest driver was {driver['segment']} ({driver['dimension']}), which changed by {_fmt(driver['change'])}"
    )
    if inner := driver.get("mostly_in"):
        text += f", mostly in {inner['segment']} ({_fmt(inner['change'])})"
    lines.append(f"{text} [{step['id']}].")
    if run.workspace.reviews:
        found = run.call("review_themes", review_arguments(data, run.workspace))
        if found["ok"] and found["data"]["negative"] and found["data"]["themes"][0]["negative_mentions"]:
            lines.append(_theme_text(found, "A likely cause: "))
    return " ".join(lines)


def _theme_text(step: dict, lead: str = "") -> str:
    d = step["data"]
    text = f"{lead}{d['negative']} of {d['reviews']} reviews{_where(d['filters'])} were negative ({d['negative_pct']}%)"
    top = d["themes"][0] if d["themes"] else None
    if top and top["negative_mentions"]:
        text += f", most often about {top['theme']} ({top['negative_mentions']} mentions)"
    text += f" [{step['id']}]."
    if d["negative_quotes"]:
        text += f' One customer wrote: "{d["negative_quotes"][0]}"'
    return text


def _reviews(ask: _Question, run) -> str:
    args = {"filters": ask.filters, "period": ask.periods[0] if ask.periods else None}
    if ask.group:
        step = run.call("query_data", {"measure": "rating", "group_by": ask.group, "period": args["period"],
                                       "order": "lowest" if _LOW.search(ask.text) else "highest"})  # fmt: skip
        if step["ok"] and step["data"].get("groups"):
            top = step["data"]["groups"][0]
            return f"{top['group']} has the {'lowest' if _LOW.search(ask.text) else 'highest'} average rating, {top['value']} [{step['id']}]."
    step = run.call("review_themes", args)
    if not step["ok"]:
        return _failed(step)
    d = step["data"]
    if "average_rating" in d and re.search(r"\b(ratings?|stars?|score)\b", ask.text, re.I):
        return f"The average rating{_where(d['filters'])} is {d['average_rating']} from {d['reviews']} reviews [{step['id']}]."
    return _theme_text(step)


def _anomaly(ask: _Question, run) -> str:
    grain = ask.group if ask.group in ("day", "week", "month") else "month" if "month" in ask.words else "week"
    step = run.call("find_anomalies", {"measure": ask.measure, "filters": ask.filters, "grain": grain})
    if not step["ok"]:
        return _failed(step)
    d = step["data"]
    if not d["anomalies"]:
        return f"Nothing unusual: all {d['periods_checked']} periods are close to the typical {_fmt(d['typical_value'])} [{step['id']}]."
    listed = "; ".join(
        f"a {a['kind']} in {a['period'].replace('week', 'the week')} ({_fmt(a['value'])})" for a in d["anomalies"][:3]
    )
    return (
        f"Compared with a typical {grain} of {_fmt(d['typical_value'])} {d['metric']}, I found {listed} [{step['id']}]."
    )


def _forecast(ask: _Question, run) -> str:
    grain = "day" if re.search(r"\b(days?|tomorrow|daily)\b", ask.text, re.I) else "week"
    count = re.search(r"\bnext (\d+) (day|week)s?\b", ask.text, re.I)
    steps = min(12, max(1, int(count[1]))) if count else 7 if grain == "day" else 4
    if re.search(r"\bnext week\b", ask.text, re.I):
        steps = 1
    step = run.call("forecast", {"measure": ask.measure, "filters": ask.filters, "grain": grain, "steps": steps})
    if not step["ok"]:
        return _failed(step)
    d, ref = step["data"], f"[{step['id']}]"
    first = d["forecast"][0]["period"].removeprefix("week starting ")
    span = f"the {grain} of {first}" if steps == 1 else f"the {steps} {grain}s from {first}"
    text = (
        f"For {span}, I expect a {d['metric']}{_where(d['filters'])} of about {_fmt(d['total_expected'])}, most likely "
        f"between {_fmt(d['total_low'])} and {_fmt(d['total_high'])} {ref}."
    )
    if d["typical_error_pct"] is not None:
        text += f" On past data, this method ({d['method']}) was off by {d['typical_error_pct']}% per {grain} on average {ref}."
    return text


def _query(ask: _Question, run) -> str:
    args: dict = {"measure": ask.measure, "filters": ask.filters, "group_by": ask.group}
    args["period"] = ask.periods[0] if ask.periods else None
    if re.search(r"\b(average|mean)\b", ask.text, re.I):
        args["agg"] = "mean"
    if ask.counts_rows:
        args |= {"agg": "count", "measure": None}
    if re.search(r"\bmargin\b", ask.text, re.I) and ask.main:
        profit = ask.ws.column("profit", ask.main.schema.measures)
        if profit:
            args |= {"measure": profit, "percent_of": ask.main.schema.primary}
    low = bool(_LOW.search(ask.text))
    args["order"] = "lowest" if low else None
    step = run.call("query_data", args)
    if not step["ok"]:
        return _failed(step)
    d, ref = step["data"], f"[{step['id']}]"
    unit = "%" if args.get("percent_of") else ""
    scope = _where(d["filters"])
    if "groups" not in d:
        return f"The {d['metric']}{scope} was {_fmt(d['value'])}{unit} {ref}."
    if "highest" in d:
        high, bottom = d["highest"], d["lowest"]
        return (
            f"The {d['metric']}{scope} was highest in {high['group']} ({_fmt(high['value'])}{unit}) and lowest in "
            f"{bottom['group']} ({_fmt(bottom['value'])}{unit}) {ref}."
        )
    first, *rest = d["groups"]
    share = f", {first['share_pct']}% of the total" if "share_pct" in first else ""
    text = f"{first['group']} had the {'lowest' if low else 'highest'} {d['metric']}{scope}: {_fmt(first['value'])}{unit}{share}"
    if rest:
        text += ". Next: " + ", ".join(f"{g['group']} ({_fmt(g['value'])}{unit})" for g in rest[:3])
    return f"{text} {ref}."


def _search(ask: _Question, run) -> str:
    step = run.call("search_text", {"query": ask.text})
    if not step["ok"]:
        return _failed(step)
    best = step["data"]["matches"][0]
    page = f", page {best['page']}" if best.get("page") else ""
    return f'The closest passage is in {best["source"]}{page}: "{best["text"]}" [{step["id"]}]'
