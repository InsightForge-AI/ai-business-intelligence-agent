"""Parse and format time periods such as 2025-03, 2025-Q1, 2025 or 2025-03-01..2025-03-15."""

import re
from dataclasses import dataclass

import pandas as pd

GRAINS = {"day": "D", "week": "W", "month": "M", "quarter": "Q", "year": "Y"}


@dataclass(frozen=True)
class Period:
    start: pd.Timestamp
    end: pd.Timestamp  # exclusive
    label: str

    def mask(self, dates: pd.Series) -> pd.Series:
        return (dates >= self.start) & (dates < self.end)

    def previous(self) -> "Period":
        for freq, pattern in (("M", r"\d{4}-\d{2}"), ("Q", r"\d{4}-Q\d"), ("Y", r"\d{4}")):
            if re.fullmatch(pattern, self.label):
                return from_pandas(pd.Period(self.start, freq=freq) - 1)
        length = self.end - self.start
        start = self.start - length
        last_day = self.start - pd.Timedelta(days=1)
        return Period(start, self.start, f"{start:%Y-%m-%d}..{last_day:%Y-%m-%d}")


def from_pandas(period: pd.Period) -> Period:
    return Period(period.start_time, (period + 1).start_time, label(period))


def label(period: pd.Period) -> str:
    kind = period.freqstr[0]
    if kind == "M":
        return f"{period.year}-{period.month:02d}"
    if kind == "Q":
        return f"{period.year}-Q{period.quarter}"
    if kind in "YA":
        return str(period.year)
    return f"{period.start_time:%Y-%m-%d}"


def parse(text: str) -> Period:
    """Raise ValueError with a helpful message when the text is not a period."""
    text = str(text).strip()
    try:
        if ".." in text:
            first, last = (pd.Timestamp(part.strip()) for part in text.split("..", 1))
            if last < first:
                raise ValueError
            return Period(first, last + pd.Timedelta(days=1), f"{first:%Y-%m-%d}..{last:%Y-%m-%d}")
        if match := re.fullmatch(r"(\d{4})[- ]?Q([1-4])", text, re.I):
            return from_pandas(pd.Period(f"{match[1]}Q{match[2]}", freq="Q"))
        if re.fullmatch(r"\d{4}", text):
            return from_pandas(pd.Period(text, freq="Y"))
        if re.fullmatch(r"\d{4}-\d{1,2}", text):
            return from_pandas(pd.Period(text, freq="M"))
        day = pd.Timestamp(text)
        if re.fullmatch(r"[A-Za-z]+ \d{4}", text):
            return from_pandas(pd.Period(day, freq="M"))
        return Period(day.normalize(), day.normalize() + pd.Timedelta(days=1), f"{day:%Y-%m-%d}")
    except (ValueError, TypeError) as exc:
        raise ValueError(f"'{text}' is not a period. Use 2025-03, 2025-Q1, 2025 or 2025-03-01..2025-03-15.") from exc
