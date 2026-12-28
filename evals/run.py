"""Score the agent: python -m evals.run --mode rules|llm [--save evals/results/NAME.json]"""

import argparse
import json
import re
import statistics
import tempfile
from pathlib import Path

from evals import holdout, questions
from insightforge.accounts import Accounts
from insightforge.agent import Agent
from insightforge.config import Settings
from insightforge.grounding import _numbers
from insightforge.store import Store
from insightforge.tools import Workspace


def score(item: dict, answer: str) -> bool:
    text = answer.lower().replace("’", "'")
    if "number" in item:
        # The answer may round, but only as far as the digits it shows, and never beyond 1%.
        want = item["number"]
        if not any(abs(v - want) <= min(tol, 0.01 * want + 1e-6) for _, v, tol in _numbers(answer)):
            return False
    if not all(re.search(rf"\b{re.escape(p.lower())}", text) for p in item.get("all", [])):
        return False
    return not item.get("any") or any(p.lower() in text for p in item["any"])


def evaluate(settings: Settings, items: list[dict], files: dict[str, bytes]) -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        store = Store(Path(folder))
        user = Accounts(store.db).guest().id
        for name, content in files.items():
            store.add(user, name, content)
        agent, rows = Agent(settings), []
        workspace = Workspace(store.all(user), agent.look)
        for item in items:
            result = agent.ask(item["q"], workspace)
            rows.append({
                "question": item["q"], "correct": score(item, result["answer"]), "answer": result["answer"],
                "ungrounded": result["ungrounded"], "mode": result["mode"], "seconds": result["seconds"],
                "tools": [[s["tool"], s["arguments"], s["ok"]] for s in result["steps"]],
            })  # fmt: skip
            print("ok  " if rows[-1]["correct"] else "FAIL", f"{result['seconds']:5.1f}s", item["q"], flush=True)
    return {
        "model": settings.llm_model if settings.mode != "rules" else "built-in planner",
        "questions": len(rows),
        "correct": sum(r["correct"] for r in rows),
        "answers_with_ungrounded_numbers": sum(bool(r["ungrounded"]) for r in rows),
        "answered_by_llm": sum(r["mode"] == "llm" for r in rows),
        "median_seconds": statistics.median(r["seconds"] for r in rows),
        "results": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["rules", "llm"], default="rules")
    parser.add_argument("--set", choices=["main", "holdout"], default="main")
    parser.add_argument("--save", type=Path)
    parser.add_argument("--min-correct", type=int, default=0, help="exit with an error below this score")
    args = parser.parse_args()
    settings = Settings(mode="rules" if args.mode == "rules" else "auto")
    if args.mode == "llm" and not Agent(settings).llm.available():
        raise SystemExit(f"The model {settings.llm_model} is not available.")
    if args.set == "main":
        files = {p.name: p.read_bytes() for p in sorted(questions.SAMPLES.iterdir())}
        report = evaluate(settings, questions.QUESTIONS, files)
    else:
        report = evaluate(settings, holdout.QUESTIONS, {k: v.encode() for k, v in holdout.FILES.items()})
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, indent=2))
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        args.save.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if report["correct"] < args.min_correct:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
