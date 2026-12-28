"""Customer review analysis and text search."""

import math
import re
from collections import Counter
from functools import lru_cache

import pandas as pd
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from .analytics import num
from .schema import Schema

THEMES: dict[str, str] = {
    "defects and quality": r"broke|broken|defect|fault|leak|crack|stopped working|cheap(?:ly)? made|poor quality|"
    r"fell apart|flims|malfunction|dead on arrival|rust|scratch",
    "delivery": r"deliver|shipping|shipped|arriv|late\b|courier|delayed|tracking",
    "price and value": r"price|expensive|overpriced|value for money|worth|cheap\b|cost",
    "customer support": r"support|customer service|helpdesk|no reply|respond|rude|representative",
    "refunds and returns": r"refund|return(?:ed|s|ing)?\b|money back|replacement",
    "packaging": r"packag|box\b|wrapped|dented",
    "ease of use": r"easy|difficult|confus|instructions|setup|set up|simple to|intuitive",
    "design and looks": r"design|colou?r|looks\b|stylish|beautiful|ugly",
    "noise": r"noisy|loud|quiet|noise",
}
_THEMES = {name: re.compile(rf"\b(?:{pattern})", re.I) for name, pattern in THEMES.items()}
_STOP = set(
    "a an and are as at be been but by did do does for from had has have how i in is it its me my of on or our so "
    "that the their them there they this to was we were what when which who why will with you your about say says "
    "said can could would should tell show give any all".split()
)


@lru_cache(maxsize=1)
def _analyzer() -> SentimentIntensityAnalyzer:
    return SentimentIntensityAnalyzer()


@lru_cache(maxsize=50_000)
def text_score(text: str) -> float:
    return _analyzer().polarity_scores(text)["compound"]


def sentiment(row_text: str, rating: float | None) -> str:
    """Trust the customer's own star rating first, and the wording only when there is none."""
    if rating is not None and not pd.isna(rating):
        return "negative" if rating <= 2 else "positive" if rating >= 4 else "neutral"
    score = text_score(row_text)
    return "negative" if score <= -0.05 else "positive" if score >= 0.05 else "neutral"


def summarise(df: pd.DataFrame, schema: Schema, quotes: int = 3) -> dict:
    texts = df[schema.text].fillna("").astype(str)
    # Star bands only make sense on a 1-5 scale.
    five_star = bool(schema.rating) and df[schema.rating].max() <= 5
    ratings = df[schema.rating] if five_star else pd.Series([None] * len(df), index=df.index)
    moods = pd.Series([sentiment(t, r) for t, r in zip(texts, ratings, strict=True)], index=df.index)
    total = len(df)
    counts = moods.value_counts()
    out: dict = {
        "reviews": total,
        "negative": int(counts.get("negative", 0)),
        "positive": int(counts.get("positive", 0)),
        "negative_pct": num(100 * counts.get("negative", 0) / total),
    }
    if schema.rating:
        out["average_rating"] = num(df[schema.rating].mean())
    themes = []
    for name, pattern in _THEMES.items():
        hit = texts.str.contains(pattern.pattern, case=False, regex=True)
        bad = hit & (moods == "negative")
        if hit.any():
            themes.append({"theme": name, "mentions": int(hit.sum()), "negative_mentions": int(bad.sum())})
    themes.sort(key=lambda t: (t["negative_mentions"], t["mentions"]), reverse=True)
    out["themes"] = themes[:6]
    negative = texts[moods == "negative"]
    if themes and themes[0]["negative_mentions"]:
        top = negative[negative.str.contains(_THEMES[themes[0]["theme"]].pattern, case=False, regex=True)]
        words = Counter(w for t in top for w in set(tokens(t)))
        out["common_words_in_top_complaint"] = [w for w, n in words.most_common(6) if n > 1]
        negative = top
    out["negative_quotes"] = [t[:220] for t in negative.drop_duplicates().head(quotes)]
    return out


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [_stem(w) for w in words if w not in _STOP and len(w) > 1]


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def search(query: str, passages: list[dict], limit: int = 4) -> list[dict]:
    """Rank passages with BM25. Each passage needs a 'text' key; matches come back with a score."""
    wanted = set(tokens(query))
    if not wanted or not passages:
        return []
    docs = [Counter(tokens(p["text"])) for p in passages]
    average = sum(sum(d.values()) for d in docs) / len(docs) or 1
    seen_in = {w: sum(w in d for d in docs) for w in wanted}
    ranked = []
    for passage, doc in zip(passages, docs, strict=True):
        size = sum(doc.values())
        score = sum(
            math.log(1 + (len(docs) - seen_in[w] + 0.5) / (seen_in[w] + 0.5))
            * doc[w] * 2.5 / (doc[w] + 1.5 * (0.25 + 0.75 * size / average))
            for w in wanted if doc[w]
        )  # fmt: skip
        if score > 0:
            ranked.append({**passage, "score": round(score, 2)})
    return sorted(ranked, key=lambda p: p["score"], reverse=True)[:limit]


def split_passages(text: str, size: int = 40) -> list[str]:
    """Group sentences into passages of about `size` words, repeating one sentence for context."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]
    passages, current = [], []
    for sentence in sentences:
        if current and sum(len(s.split()) for s in current) + len(sentence.split()) > size:
            passages.append(" ".join(current))
            current = current[-1:]
        current.append(sentence)
    return passages + ([" ".join(current)] if current else [])
