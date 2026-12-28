"""30 questions with known answers.

Expected values are worked out here with the csv module only, so a bug in the app's own analytics
cannot also hide in the answer key.
"""

import csv
from collections import defaultdict
from pathlib import Path

SAMPLES = Path(__file__).parent.parent / "insightforge" / "samples"


def _read(name: str) -> list[dict]:
    with open(SAMPLES / name, newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


SALES, REVIEWS = _read("sales.csv"), _read("reviews.csv")


def total(column: str, **where: str) -> float:
    """Sum a column. `month` matches the start of the date, everything else must be equal."""
    return sum(float(r[column]) for r in SALES if _match(r, where))


def _match(row: dict, where: dict) -> bool:
    return all(row["date"].startswith(v) if k == "month" else row[k] == v for k, v in where.items())


def by(column: str, key: str, **where: str) -> list[tuple[str, float]]:
    groups: dict[str, float] = defaultdict(float)
    for row in SALES:
        if _match(row, where):
            groups[row["date"][:7] if key == "month" else row[key]] += float(row[column])
    return sorted(groups.items(), key=lambda item: item[1], reverse=True)


def q2(column: str) -> float:
    return sum(total(column, month=f"2025-0{m}") for m in (4, 5, 6))


def rating(product: str) -> float:
    scores = [int(r["rating"]) for r in REVIEWS if r["product"] == product]
    return sum(scores) / len(scores)


feb, mar = total("revenue", month="2025-02"), total("revenue", month="2025-03")
apr, may = total("revenue", month="2025-04"), total("revenue", month="2025-05")
products = sorted({r["product"] for r in SALES})
march_kettle = [r for r in REVIEWS if r["product"] == "Aurora Kettle" and r["date"].startswith("2025-03")]
NO_DATA = ["no data", "not contain", "does not", "do not", "can't", "cannot", "not available", "no information",
           "not cover", "no region", "not found", "no product", "only cover", "not include", "nothing"]  # fmt: skip

# number: must appear (within rounding). all: every phrase must appear. any: at least one must appear.
QUESTIONS: list[dict] = [
    {"q": "What was total revenue?", "number": total("revenue")},
    {"q": "What was total revenue in March 2025?", "number": mar},
    {"q": "How much profit did we make in Q2 2025?", "number": q2("profit")},
    {"q": "How many units of Trail Bottle were sold in May?", "number": total("units", product="Trail Bottle", month="2025-05")},
    {"q": "How many orders did we get in April?", "number": sum(r["date"].startswith("2025-04") for r in SALES)},
    {"q": "What was revenue in the West region in January?", "number": total("revenue", region="West", month="2025-01")},
    {"q": "What was online revenue in June?", "number": total("revenue", channel="Online", month="2025-06")},
    {"q": "What is our average revenue per order?", "number": total("revenue") / len(SALES)},
    {"q": "What was our profit margin overall?", "number": 100 * total("profit") / total("revenue")},
    {"q": "Which product has the highest revenue?", "all": [by("revenue", "product")[0][0]], "number": by("revenue", "product")[0][1]},
    {"q": "Which product sold the fewest units?", "all": [by("units", "product")[-1][0]]},
    {"q": "Which region has the lowest revenue?", "all": [by("revenue", "region")[-1][0]]},
    {"q": "What was our best month for revenue?", "any": [by("revenue", "month")[0][0], "May"]},
    {"q": "Which channel brings in more profit?", "all": [by("profit", "channel")[0][0]]},
    {"q": "What was the top product in the South in Q1 2025?", "all": [max(products, key=lambda p: sum(total("revenue", product=p, region="South", month=f"2025-0{m}") for m in (1, 2, 3)))]},
    {"q": "Show me the revenue trend by month", "any": [f"{by('revenue', 'month')[0][1]:,.0f}", f"{by('revenue', 'month')[0][1]:.0f}"]},
    {"q": "Why did sales drop in March?", "all": ["Aurora Kettle", "West"], "any": ["leak", "defect", "quality"]},
    {"q": "What drove the revenue increase in May compared with April?", "all": ["Trail Bottle"]},
    {"q": "Compare revenue in February and March", "number": abs(mar - feb)},
    {"q": "By what percentage did revenue change from April to May?", "number": 100 * abs(may - apr) / apr},
    {"q": "Why did Aurora Kettle revenue fall in March?", "all": ["West"], "any": ["leak", "defect", "quality"]},
    {"q": "What do customers complain about most?", "any": ["defect", "quality", "leak"]},
    {"q": "What is the average rating for the Aurora Kettle?", "number": rating("Aurora Kettle")},
    {"q": "How many reviews did the Aurora Kettle get in March?", "number": len(march_kettle)},
    {"q": "How many days do customers have to return an item?", "number": 45},
    {"q": "How long is the warranty on the Breeze Fan?", "any": ["2 year", "2-year", "two year", "two-year"]},
    {"q": "How many kettle units are on hold according to the warehouse notice?", "number": 640},
    {"q": "What was revenue in 2019?", "any": NO_DATA, "refuse": True},
    {"q": "What was revenue in the Antarctica region?", "any": NO_DATA, "refuse": True},
    {"q": "How many employees do we have?", "any": NO_DATA, "refuse": True},
]  # fmt: skip
