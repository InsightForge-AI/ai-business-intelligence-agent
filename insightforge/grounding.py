"""Check that every number in an answer really came from the evidence."""

import json
import re

_NUMBER = re.compile(
    r"(?<![\w.])[-−+]?[$€£₹]?\s?(\d[\d,]*(?:\.\d+)?)\s*(%|(?:k|m|bn|b|thousand|million|billion)\b)?", re.I
)
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}
_IGNORE = re.compile(
    r"\[E\d+(?:\s*,\s*E?\d+)*\]"  # citations
    r"|\b\d{4}-(?:\d{2}(?:-\d{2})?|Q\d)\b"  # dates, checked separately below
    r"|^\s*\d+[.)]\s",  # list numbering
    re.M,
)
_DATES = re.compile(r"\b\d{4}-(?:\d{2}(?:-\d{2})?|Q\d)\b")


def _numbers(text: str) -> list[tuple[str, float, float]]:
    """Return (as written, value, rounding tolerance) for each number."""
    found = []
    for match in _NUMBER.finditer(text):
        digits, unit = match[1].replace(",", ""), (match[2] or "").lower()
        scale = _SCALE.get(unit, 1)
        decimals = len(digits.split(".")[1]) if "." in digits else 0
        found.append((match[0].strip(), float(digits) * scale, 0.5 * 10**-decimals * scale + 1e-9))
    return found


def _percentages(node: object, inside: bool = False) -> list[float]:
    """Evidence values that really are percentages: *_pct fields and results marked with the unit %."""
    if isinstance(node, dict):
        whole = node.get("unit") == "%"
        return [x for k, v in node.items() for x in _percentages(v, inside or whole or k.endswith("_pct"))]
    if isinstance(node, list):
        return [x for item in node for x in _percentages(item, inside)]
    if isinstance(node, str):
        return [value for written, value, _ in _numbers(node) if written.endswith("%")]
    return [abs(float(node))] if inside and isinstance(node, int | float) else []


def ungrounded(answer: str, evidence: list[dict], question: str = "") -> list[str]:
    """Numbers and dates in the answer that appear in neither the evidence nor the question."""
    source = json.dumps(evidence, ensure_ascii=False) + " " + question
    known = [value for _, value, _ in _numbers(re.sub(r"[-_/]", " ", source))]
    percentages = _percentages([*evidence, question])
    missing = [d for d in _DATES.findall(answer) if d not in source]
    for written, value, tolerance in _numbers(_IGNORE.sub(" ", answer)):
        allowed = percentages if written.endswith("%") else known
        if not any(abs(value - k) <= tolerance for k in allowed):
            missing.append(written)
    return list(dict.fromkeys(missing))
