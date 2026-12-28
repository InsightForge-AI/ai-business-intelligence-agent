"""Questions about a business the app was not developed on: a coffee chain with other column names,
dates that cross a year end, semicolon-separated files and comments without star ratings.

The planted story: in January 2025 the Harbour branch's Iced Latte sales collapse because the ice
machine is broken.
"""

import random
from datetime import date, timedelta

DRINKS = {"Espresso": 2.5, "Iced Latte": 4.5, "Green Tea": 3.0, "Hot Chocolate": 4.0}
BRANCHES = ["Harbour", "Old Town", "Airport"]
_rng = random.Random(21)


def _orders() -> list[tuple]:
    rows, day = [], date(2024, 10, 1)
    while day <= date(2025, 2, 28):
        for branch in BRANCHES:
            for drink, price in DRINKS.items():
                broken = drink == "Iced Latte" and branch == "Harbour" and (day.year, day.month) == (2025, 1)
                count = 0 if broken and _rng.random() < 0.9 else _rng.randint(1, 4)
                if drink == "Iced Latte" and branch == "Harbour" and not broken:
                    count += 5
                if count:
                    rows.append((day, branch, drink, count, round(count * price, 2)))
        day += timedelta(days=1)
    return rows


def _comments() -> list[tuple]:
    good = ["Lovely staff and the espresso is excellent here.", "Great coffee and a really beautiful place to sit."]
    bad = ["Ice machine broken again, no iced latte for me. Awful.", "The ice machine is still broken. Terrible visit."]
    rows, day = [], date(2024, 10, 3)
    while day <= date(2025, 2, 26):
        rows.append((day, _rng.choice(BRANCHES), _rng.choice(good)))
        if (day.year, day.month) == (2025, 1):
            rows.append((day, "Harbour", _rng.choice(bad)))
        day += timedelta(days=2)
    return rows


ORDERS, COMMENTS = _orders(), _comments()
FILES = {
    "till_export.csv": "Sale Date;Branch;Drink;Qty;Net Sales\n"
    + "".join(f"{d:%d/%m/%Y};{b};{k};{q};${s:,.2f}\n" for d, b, k, q, s in ORDERS),
    "comments.csv": "Date,Branch,Comment\n" + "".join(f'{d},{b},"{c}"\n' for d, b, c in COMMENTS),
    "staff_guide.txt": "Opening hours are 7 am to 6 pm on weekdays.\nLoyalty cards give a free drink after 9 purchases.\n",
}


def _sum(index: int, branch: str = "", drink: str = "", month: str = "") -> float:
    return sum(
        r[index] for r in ORDERS if r[1].startswith(branch) and r[2].startswith(drink) and f"{r[0]}".startswith(month)
    )


_dec, _jan = _sum(4, month="2024-12"), _sum(4, month="2025-01")
_NO = ["no data", "not contain", "does not", "do not", "can't", "cannot", "not available", "not include", "not cover",
       "no information", "nothing", "only cover"]  # fmt: skip

QUESTIONS = [
    {"q": "What were total net sales?", "number": _sum(4)},
    {"q": "What were net sales at the Airport branch in November?", "number": _sum(4, "Airport", month="2024-11")},
    {"q": "Which drink earns the most?", "all": [max(DRINKS, key=lambda d: _sum(4, drink=d))]},
    {
        "q": "Which branch sold the least in February 2025?",
        "all": [min(BRANCHES, key=lambda b: _sum(4, b, month="2025-02"))],
    },
    {"q": "How many Green Tea drinks did we sell in December?", "number": _sum(3, drink="Green Tea", month="2024-12")},
    {"q": "Why did sales fall in January?", "all": ["Iced Latte", "Harbour"]},
    {
        "q": "By what percent did net sales change between December and January?",
        "number": 100 * abs(_jan - _dec) / _dec,
    },
    {"q": "What are customers unhappy about at Harbour?", "any": ["ice machine", "broken", "defect"]},
    {"q": "What was the average sale value?", "number": _sum(4) / len(ORDERS)},
    {"q": "After how many purchases is there a free drink?", "number": 9},
    {"q": "What were sales in the Downtown branch?", "any": _NO},
    {"q": "What were net sales in 2022?", "any": _NO},
]
