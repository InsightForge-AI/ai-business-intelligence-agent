"""Every number the product shows is calculated here, in pandas, never by a language model."""

import pandas as pd

from . import periods
from .periods import Period
from .schema import Schema


def num(value: object) -> float | int | None:
    if value is None or pd.isna(value):
        return None
    value = round(float(value), 2)
    return int(value) if value.is_integer() else value


def pct(change: float, base: float) -> float | None:
    return num(100 * change / abs(base)) if base else None


def value_of(df: pd.DataFrame, measure: str | None, agg: str) -> float:
    if agg == "count" or measure is None:
        return float(len(df))
    return float(df[measure].agg(agg)) if len(df) else 0.0


def group_keys(df: pd.DataFrame, schema: Schema, group_by: str) -> pd.Series:
    if group_by in periods.GRAINS and schema.date:
        return df[schema.date].dt.to_period(periods.GRAINS[group_by])
    return df[group_by]


def aggregate(
    df: pd.DataFrame, schema: Schema, measure: str | None, agg: str, group_by: str | None = None,
    descending: bool = True, limit: int = 12, ratio_to: str | None = None,
) -> dict:  # fmt: skip
    """One total, or one value per group. With ratio_to: sum(measure) / sum(ratio_to) as a percentage."""

    def compute(part: pd.DataFrame) -> float:
        if ratio_to:
            base = part[ratio_to].sum()
            return 100 * part[measure].sum() / base if base else float("nan")
        return value_of(part, measure, agg)

    out: dict = {"rows_used": len(df), "value": num(compute(df))}
    if not group_by:
        return out
    keys = group_keys(df, schema, group_by)
    is_time = isinstance(keys.dtype, pd.PeriodDtype)
    values = {key: compute(part) for key, part in df.groupby(keys, observed=True)}
    series = pd.Series(values, dtype=float).dropna()
    if is_time:
        if group_by != "day" and agg in ("sum", "count") and not ratio_to and len(series):
            # A quiet month is a real zero, not a missing point.
            series = series.reindex(pd.period_range(series.index.min(), series.index.max()), fill_value=0)
        ordered = series.sort_index().tail(60)
        names = [periods.label(k) for k in ordered.index]
        out["highest"] = {"group": names[int(ordered.argmax())], "value": num(ordered.max())}
        out["lowest"] = {"group": names[int(ordered.argmin())], "value": num(ordered.min())}
    else:
        ordered = series.sort_values(ascending=not descending, kind="stable").head(limit)
        names = [str(k) for k in ordered.index]
    out["groups"] = [{"group": name, "value": num(v)} for name, v in zip(names, ordered, strict=True)]
    if agg == "sum" and not ratio_to and not is_time and series.sum() > 0 and (series >= 0).all():
        for row, v in zip(out["groups"], ordered, strict=True):
            row["share_pct"] = num(100 * v / series.sum())
    out["total_groups"] = len(series)
    return out


def _drivers(a: pd.DataFrame, b: pd.DataFrame, measure: str | None, agg: str, dimension: str) -> pd.DataFrame:
    def by_value(part: pd.DataFrame) -> pd.Series:
        grouped = part.groupby(dimension, observed=True)
        return grouped.size() if agg == "count" or measure is None else grouped[measure].agg(agg)

    table = pd.DataFrame({"before": by_value(a), "after": by_value(b)}).fillna(0.0)
    table["change"] = table["after"] - table["before"]
    return table


def _best_split(
    a: pd.DataFrame, b: pd.DataFrame, measure: str | None, agg: str, dimensions: list[str]
) -> list[tuple[float, str, pd.DataFrame]]:
    """Rank dimensions by how much one value moved beyond its fair share of the overall change.

    If the total falls 10%, every region falling 10% explains nothing. One region falling 60%
    while the rest hold steady explains a lot. "Excess" measures exactly that difference.
    """
    ranked = []
    for dimension in dimensions:
        table = _drivers(a, b, measure, agg, dimension)
        if len(table) < 2:
            continue
        total_before, total_change = table["before"].sum(), table["change"].sum()
        if agg == "mean":
            excess = table["change"]
            direction = value_of(b, measure, agg) - value_of(a, measure, agg)
        else:
            fair = table["before"] / total_before if total_before else 1 / len(table)
            excess = table["change"] - fair * total_change
            direction = total_change
        table["excess"] = excess * (1 if direction >= 0 else -1)
        table = table.sort_values("excess", ascending=False)
        ranked.append((float(table["excess"].iloc[0]), dimension, table))
    return sorted(ranked, key=lambda item: item[0], reverse=True)


def compare(
    df: pd.DataFrame, schema: Schema, measure: str | None, agg: str, before: Period, after: Period,
    dimensions: list[str],
) -> dict:  # fmt: skip
    """Compare two periods, then find which segment drove the change and drill into it once."""
    dates = df[schema.date]
    a, b = df[before.mask(dates)], df[after.mask(dates)]
    total_a, total_b = value_of(a, measure, agg), value_of(b, measure, agg)
    change = total_b - total_a
    out: dict = {
        "before": {"period": before.label, "value": num(total_a), "rows": len(a)},
        "after": {"period": after.label, "value": num(total_b), "rows": len(b)},
        "change": num(change),
        "change_pct": pct(change, total_a),
        "direction": "up" if change > 0 else "down" if change < 0 else "flat",
    }

    def rows(table: pd.DataFrame, count: int = 4) -> list[dict]:
        result = []
        for name, row in table.head(count).iterrows():
            item = {
                "segment": str(name), "before": num(row["before"]), "after": num(row["after"]),
                "change": num(row["change"]), "change_pct": pct(row["change"], row["before"]),
            }  # fmt: skip
            result.append(item)
        return result

    if not (len(a) and len(b)):
        return out
    ranked = _best_split(a, b, measure, agg, dimensions)
    out["drivers"] = [{"dimension": d, "segments": rows(t)} for _, d, t in ranked[:3]]
    if ranked and change and ranked[0][0] > 0:
        _, dimension, table = ranked[0]
        segment = table.index[0]
        main = {"dimension": dimension, **rows(table, 1)[0]}
        inside = _best_split(
            a[a[dimension] == segment], b[b[dimension] == segment], measure, agg,
            [d for d in dimensions if d != dimension],
        )  # fmt: skip
        if inside and inside[0][0] > 0:
            main["mostly_in"] = {"dimension": inside[0][1], **rows(inside[0][2], 1)[0]}
        out["main_driver"] = main
        if agg != "mean":
            out["change_without_main_driver"] = num(change - table["change"].iloc[0])
    return out


def complete_series(df: pd.DataFrame, schema: Schema, measure: str | None, agg: str, grain: str) -> pd.Series:
    """One value per period, with quiet periods as zero and half-finished first and last periods left out."""
    series = {}
    for key, part in df.groupby(group_keys(df, schema, grain), observed=True):
        series[key] = value_of(part, measure, agg)
    values = pd.Series(series, dtype=float).sort_index()
    if agg in ("sum", "count") and len(values):
        values = values.reindex(pd.period_range(values.index.min(), values.index.max()), fill_value=0)
        first, last = df[schema.date].min(), df[schema.date].max()
        if grain != "day" and values.index[0].start_time.date() < first.date():
            values = values.iloc[1:]
        if grain != "day" and len(values) and values.index[-1].end_time.date() > last.date():
            values = values.iloc[:-1]
    return values


def anomalies(df: pd.DataFrame, schema: Schema, measure: str | None, agg: str, grain: str) -> tuple[dict, list[dict]]:
    """Flag periods far from the typical level, using the median so outliers cannot hide themselves."""
    values = complete_series(df, schema, measure, agg, grain)
    typical = values.median() if len(values) else 0.0
    spread = 1.4826 * (values - typical).abs().median() if len(values) else 0.0
    spread = max(spread, 0.02 * abs(typical))
    found = [
        {
            "period": periods.label(key), "value": num(v), "difference_from_typical": num(v - typical),
            "difference_pct": pct(v - typical, typical), "kind": "spike" if v > typical else "drop",
        }
        for key, v in values.items()
        if spread and abs(v - typical) > 3 * spread
    ]  # fmt: skip
    found.sort(key=lambda row: abs(row["difference_from_typical"]), reverse=True)
    points = [{"label": periods.label(k), "value": num(v)} for k, v in values.tail(60).items()]
    result = {"typical_value": num(typical), "periods_checked": len(values), "anomalies": found[:8]}
    return result, points
