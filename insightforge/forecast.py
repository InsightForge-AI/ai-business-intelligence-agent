"""Forecasting that has to earn its place: a trained model is used only if it beats simple guesses on past data."""

import numpy as np
import pandas as pd

from . import periods
from .analytics import num

MIN_POINTS = 12
_LAGS = 3


def last_value(history: np.ndarray, steps: int) -> np.ndarray:
    return np.full(steps, history[-1])


def recent_average(history: np.ndarray, steps: int) -> np.ndarray:
    return np.full(steps, history[-4:].mean())


def seasonal(season: int):
    def predict(history: np.ndarray, steps: int) -> np.ndarray:
        return np.array([history[len(history) - season + i % season] for i in range(steps)])

    return predict


def regression(season: int | None):
    """Ridge regression on the trend, the last few values and, for daily data, the day of the week."""

    def features(values: np.ndarray, at: int, length: int) -> np.ndarray:
        row = [1.0, at / length, *values[at - _LAGS : at]]
        if season:
            row += [float(at % season == day) for day in range(season)]
        return np.array(row)

    def predict(history: np.ndarray, steps: int) -> np.ndarray:
        scale = np.abs(history).mean() or 1.0
        values, length = history / scale, len(history)
        x = np.array([features(values, i, length) for i in range(_LAGS, length)])
        penalty = np.eye(x.shape[1])
        penalty[0, 0] = 0  # never shrink the overall level
        weights = np.linalg.solve(x.T @ x + penalty + 1e-9 * np.eye(len(penalty)), x.T @ values[_LAGS:])
        for step in range(steps):
            values = np.append(values, features(values, length + step, length) @ weights)
        return values[length:] * scale

    return predict


def _candidates(grain: str) -> dict:
    season = {"day": 7}.get(grain)
    models = {"last value": last_value, "recent average": recent_average, "regression model": regression(season)}
    if season:
        models["same day last week"] = seasonal(season)
    return models


def _backtest(values: np.ndarray, model, steps: int, starts: list[int]) -> np.ndarray:
    """Errors from pretending to stand at each past point and forecasting what came next."""
    return np.array([values[s : s + steps] - model(values[:s], steps) for s in starts])


def forecast(series: pd.Series, grain: str, steps: int) -> tuple[dict, list[dict]]:
    """Pick the method on older data, measure it on newer data it was not picked on, then predict."""
    values = series.to_numpy(float)
    if len(values) < MIN_POINTS + steps:
        raise ValueError(
            f"A forecast of {steps} {grain}s needs at least {MIN_POINTS + steps} complete {grain}s of data. "
            f"There are {len(values)}. Try a shorter forecast or a smaller time step."
        )
    first = max(8, len(values) // 3, len(values) - steps - 40)
    starts = list(range(first, len(values) - steps + 1))
    split = max(1, int(len(starts) * 0.6))
    models = _candidates(grain)
    # Pick on earlier starting points only. Leave a gap so the two sets never share a predicted value.
    choose, check = starts[: max(1, split - steps + 1)], starts[split:] or starts[-1:]
    picking = {name: float(np.abs(_backtest(values, m, steps, choose)).mean()) for name, m in models.items()}
    chosen = min(picking, key=picking.get)
    errors = _backtest(values, models[chosen], steps, check)
    baseline = float(np.abs(_backtest(values, last_value, steps, check)).mean())
    typical = float(np.abs(errors).mean())
    every = _backtest(values, models[chosen], steps, starts)
    margin = np.maximum.accumulate(np.quantile(np.abs(every), 0.8, axis=0))
    total_margin = float(np.quantile(np.abs(every.sum(axis=1)), 0.8))
    predicted = models[chosen](values, steps)
    floor = 0.0 if (values >= 0).all() else -np.inf
    predicted = np.maximum(predicted, floor)
    future = [series.index[-1] + i + 1 for i in range(steps)]
    rows = [
        {"period": periods.label(p), "expected": num(v), "low": num(max(v - m, floor)), "high": num(v + m)}
        for p, v, m in zip(future, predicted, margin, strict=True)
    ]
    total, average = float(predicted.sum()), float(np.abs(values).mean())
    result = {
        "forecast": rows,
        "total_expected": num(total),
        "total_low": num(max(total - total_margin, floor)),
        "total_high": num(total + total_margin),
        "same_length_before": num(values[-steps:].sum()),
        "method": chosen,
        "typical_error_pct": num(100 * typical / average) if average else None,
        "last_value_error_pct": num(100 * baseline / average) if average else None,
        "beats_last_value": typical < baseline,
        "tests_on_past_data": len(check),
    }
    history = [{"label": periods.label(k), "value": num(v)} for k, v in series.tail(40).items()]
    ahead = [{"label": r["period"], "value": r["expected"], "low": r["low"], "high": r["high"]} for r in rows]
    return result, history + ahead
