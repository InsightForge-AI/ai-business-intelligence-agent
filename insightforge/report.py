"""Turn saved answers into a Markdown report people can share."""

import re

LABELS = {
    "query_data": "Calculated from the data",
    "compare_periods": "Compared two periods",
    "find_anomalies": "Looked for unusual periods",
    "forecast": "Forecast from past data",
    "review_themes": "Analysed customer reviews",
    "search_text": "Searched documents and reviews",
    "look_at_image": "Looked at an image",
}


def _cell(value: object) -> str:
    if value is None:
        return ""
    text = f"{value:,}" if isinstance(value, int | float) and not isinstance(value, bool) else str(value)
    return re.sub(r"\s+", " ", text).replace("|", "\\|")


def to_markdown(runs: list[dict], title: str = "InsightForge report") -> str:
    lines = [f"# {title}", ""]
    for run in runs:
        lines += [f"## {run['question']}", "", run["answer"], ""]
        if run.get("ungrounded"):
            lines += [f"> Check before using: {', '.join(run['ungrounded'])} could not be matched to the data.", ""]
        for step in run["steps"]:
            if not step["ok"]:
                continue
            lines += [f"**{step['id']}. {LABELS.get(step['tool'], step['tool'])}**", ""]
            if chart := step.get("chart"):
                caption = chart["title"] + (f" ({chart['subtitle']})" if chart.get("subtitle") else "")
                lines += [f"| {_cell(caption)} | Value |", "|---|---:|"]
                lines += [f"| {_cell(p['label'])} | {_cell(p['value'])} |" for p in chart["points"]] + [""]
        source = run["model"] if run["mode"] == "llm" else "the built-in planner"
        lines += [f"*Answered by {source} on {run['created'][:10]}.*", ""]
    return "\n".join(lines)
