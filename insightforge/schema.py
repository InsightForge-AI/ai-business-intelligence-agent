"""Work out what each column means, so users never have to rename anything."""

import re
from dataclasses import dataclass, field

import pandas as pd

# The first name in each group is the preferred headline measure within it.
SYNONYMS: list[list[str]] = [
    ["revenue", "sales", "turnover", "net sales", "gross sales", "sales amount", "total sales", "amount",
     "total", "order value", "income", "earnings"],
    ["profit", "net profit", "gross profit"],
    ["cost", "costs", "expenses", "expense", "spend", "cogs"],
    ["units", "quantity", "qty", "units sold", "volume", "items"],
    ["product", "item", "product name", "sku name", "article"],
    ["region", "area", "territory", "location", "state", "country", "city", "store"],
    ["channel", "source", "platform"],
    ["category", "department", "segment", "type"],
    ["rating", "stars", "score", "review score"],
]  # fmt: skip

_AVERAGED = re.compile(r"price|rate|ratio|margin|percent|pct|%|rating|stars|score|avg|average|discount|age\b", re.I)
_ID = re.compile(r"(^|[\s_])(id|no|number|code|ref|zip|phone)$|^id[\s_]|[a-z]I[dD]$", re.I)

_TEXT = re.compile(r"review|comment|feedback|message|opinion|description|text|body", re.I)


def norm(text: object) -> str:
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(text))
    return re.sub(r"[^a-z0-9]+", " ", spaced.lower()).strip()


def synonyms_of(name: str) -> list[str]:
    key = norm(name)
    return next((group for group in SYNONYMS if key in group), [key])


@dataclass
class Schema:
    date: str | None = None
    measures: list[str] = field(default_factory=list)
    dimensions: list[str] = field(default_factory=list)
    text: str | None = None
    rating: str | None = None
    row_id: str | None = None  # a column that is different on every row, such as order_id

    @property
    def is_reviews(self) -> bool:
        return self.text is not None

    @property
    def primary(self) -> str | None:
        """The measure people mean when they just say 'sales' or 'how are we doing'."""
        for group in SYNONYMS[:4]:
            for word in group:
                for measure in self.measures:
                    if norm(measure) == word:
                        return measure
        additive = [m for m in self.measures if default_agg(m) == "sum"]
        return (additive or self.measures or [None])[0]


def default_agg(measure: str) -> str:
    return "mean" if _AVERAGED.search(measure) else "sum"


def infer(df: pd.DataFrame) -> Schema:
    schema = Schema()
    rows = len(df)
    for name in df.columns:
        column = df[name]
        distinct = column.nunique()
        if pd.api.types.is_datetime64_any_dtype(column):
            schema.date = schema.date or name
        elif _ID.search(name):
            if distinct == rows:
                schema.row_id = schema.row_id or name
        elif pd.api.types.is_bool_dtype(column):
            schema.dimensions.append(name)
        elif pd.api.types.is_numeric_dtype(column):
            if norm(name) in ("year", "month", "quarter", "week"):
                schema.dimensions.append(name)
            elif norm(name) in SYNONYMS[8]:
                schema.rating = name
                schema.measures.append(name)
            else:
                schema.measures.append(name)
        else:
            length = column.dropna().astype(str).str.len().mean()
            is_prose = length > 25 and distinct > 0.3 * rows
            if is_prose or (length > 12 and _TEXT.search(name)):
                schema.text = schema.text or name
            elif distinct <= max(50, 0.2 * rows) and (distinct < rows or rows <= 50):
                schema.dimensions.append(name)
    return schema
