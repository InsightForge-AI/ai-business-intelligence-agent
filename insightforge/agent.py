"""The agent loop: choose a tool, look at the result, decide what to do next, answer with evidence."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import planner
from .config import Settings
from .grounding import ungrounded
from .llm import LLM, LLMError
from .schema import norm
from .tools import ToolError, Workspace, review_arguments

SYSTEM = """You are InsightForge, a careful business analyst. Answer using ONLY results from your tools.

The user's files:
{files}

How to work:
- Call a tool before answering. Never calculate or estimate numbers yourself.
- For "why" questions: first call compare_periods. Then, if there are reviews, call review_themes for the product \
and period it points to, to find the likely cause.
- To count orders, reviews or rows, use query_data with agg "count". For an average per order, use agg "mean" with no group_by.
- Use the measure the user asked about. Only filter by things the user named, or that a tool result pointed to.
- If a tool returns an error, correct the call using its message, or tell the user the data does not cover it.
- For questions about the future, use forecast. Give the expected value and the low to high range.
- For facts about policies, targets, notices or plans, use search_text.

How to answer:
- 2 to 4 short sentences in plain English, starting with the direct answer.
- Copy numbers exactly from tool results, and cite the result after each fact, like [E1].
- A pattern in the data shows what happened together, not proof of the cause. Say "likely" about causes.
- If the files do not contain the answer, say so plainly. Do not guess."""


@dataclass
class Run:
    """Tool calls made for one question. Each successful result becomes numbered evidence."""

    workspace: Workspace
    steps: list[dict] = field(default_factory=list)

    def call(self, name: str, arguments: dict) -> dict:
        arguments = {k: v for k, v in (arguments or {}).items() if v not in (None, "", {})}
        for step in self.steps:
            if step["ok"] and step["tool"] == name and step["arguments"] == arguments:
                return step
        step: dict = {"id": f"E{len(self.steps) + 1}", "tool": name, "arguments": arguments, "ok": True}
        try:
            step |= self.workspace.call(name, arguments)
        except ToolError as exc:
            step |= {"ok": False, "error": str(exc), "data": None, "chart": None}
        self.steps.append(step)
        return step

    @property
    def evidence(self) -> list[dict]:
        """Everything the answer may quote: tool results, tool errors, and the dates each file covers."""
        covered = [
            {k: v for k, v in s.summary().items() if k in ("rows", "from", "to")} for s in self.workspace.sources
        ]
        return [s["data"] if s["ok"] else {"error": s["error"]} for s in self.steps] + covered


class Agent:
    def __init__(self, settings: Settings, llm: LLM | None = None):
        self.settings = settings
        self.llm = llm or LLM(settings)

    @property
    def look(self) -> Callable[[Path, str], str] | None:
        return self.llm.look if self.llm.can_see() else None

    def ask(self, question: str, workspace: Workspace) -> dict:
        started = time.perf_counter()
        notice = None
        if not workspace.sources:
            return self._result(
                Run(workspace), "Upload a file first, or load the sample data.", "rules", None, started, question
            )
        if self.settings.mode != "rules" and self.llm.available():
            run = Run(workspace)
            try:
                answer = self._with_llm(question, run)
                return self._result(run, answer, "llm", None, started, question)
            except LLMError as exc:
                notice = f"Answered by the built-in planner because {exc}."
        elif self.settings.mode != "rules":
            notice = "Answered by the built-in planner because no language model is available."
        run = Run(workspace)
        answer = planner.answer(question, run)
        return self._result(run, answer, "rules", notice, started, question)

    def _with_llm(self, question: str, run: Run) -> str:
        files = "\n".join(f"- {json.dumps(_profile(s), ensure_ascii=False)}" for s in run.workspace.sources)
        messages = [{"role": "system", "content": SYSTEM.format(files=files)}, {"role": "user", "content": question}]
        specs = [tool.spec() for tool in run.workspace.tools().values()]
        nudged = False
        for _ in range(self.settings.max_steps):
            reply = self.llm.chat(messages, specs)
            messages.append({**reply.raw, "role": "assistant"})
            if reply.calls:
                for call in reply.calls:
                    step = run.call(call.name, call.arguments)
                    messages.append(self.llm.tool_result(call, _for_model(step, run, question)))
                continue
            if not run.steps and not nudged:
                nudged = True
                messages.append({"role": "user", "content": self._look_first(question, run)})
                continue
            if reply.text:
                return self._corrected(question, reply.text, run, messages)
            break
        messages.append({"role": "user", "content": "Stop using tools. Answer now from the results above."})
        reply = self.llm.chat(messages)
        if not reply.text:
            raise LLMError("the model did not produce an answer")
        return self._corrected(question, reply.text, run, messages)

    @staticmethod
    def _look_first(question: str, run: Run) -> str:
        """The model answered without looking. Do the document search for it, and let it continue."""
        text = "Check with a tool before answering."
        if run.workspace.documents:
            step = run.call("search_text", {"query": question})
            text += f" A search for the question returned: {_for_model(step, run, question)}"
        return text

    def _corrected(self, question: str, answer: str, run: Run, messages: list[dict]) -> str:
        """Give the model one chance to remove numbers that are not in the evidence."""
        bad = ungrounded(answer, run.evidence, question)
        if not bad:
            return answer
        messages.append({"role": "user", "content": (
            f"These numbers are not in any tool result: {', '.join(bad)}. Rewrite the answer using only numbers "
            "copied from the results. Reply with the answer only.")})  # fmt: skip
        retry = self.llm.chat(messages).text
        return retry if retry and len(ungrounded(retry, run.evidence, question)) < len(bad) else answer

    def _result(self, run: Run, answer: str, mode: str, notice: str | None, started: float, question: str) -> dict:
        return {
            "answer": answer,
            "mode": mode,
            "model": self.settings.llm_model if mode == "llm" else None,
            "notice": notice,
            "steps": run.steps,
            "ungrounded": ungrounded(answer, run.evidence, question),
            "seconds": round(time.perf_counter() - started, 1),
        }


def _profile(source) -> dict:
    """What the model needs to know about a file: columns, example values and dates. Never the raw rows."""
    summary = source.summary()
    out = {k: summary[k] for k in ("name", "kind", "rows", "from", "to", "measures") if summary.get(k)}
    if source.pages and source.pages[0]:
        out["starts_with"] = source.pages[0][:120]
    if source.schema and source.schema.row_id:
        out["each_row_is"] = f"one {source.schema.row_id}"
    if source.table is not None:
        if source.kind == "table" and source.schema.primary:
            out["main_measure"] = f"{source.schema.primary} (use this when the user says sales or performance)"
        out["dimensions"] = {
            d: [str(v) for v in source.table[d].dropna().unique()[:8]] for d in source.schema.dimensions
        }
    return out


def _uninvited(step: dict, run: Run, question: str) -> list[str]:
    """Filters that neither the user nor an earlier result mentioned."""
    earlier = json.dumps([s["data"] for s in run.steps if s is not step and s["ok"]], ensure_ascii=False)
    said = f"{norm(question)} {norm(earlier)}"
    filters = (step["data"] or {}).get("filters", {})
    return [v for k, v in filters.items() if k != "period" and not any(norm(x) in said for x in v.split(", "))]


def _for_model(step: dict, run: Run, question: str) -> str:
    workspace = run.workspace
    if not step["ok"]:
        return f"Error: {step['error']}"
    text = f"[{step['id']}] {json.dumps(step['data'], ensure_ascii=False)}"[:6000]
    if extra := _uninvited(step, run, question):
        text += f"\nWarning: the user did not mention {', '.join(extra)}. Call again without that filter."
    if step["tool"] == "compare_periods" and workspace.reviews and step["data"].get("main_driver"):
        # Small models tend to stop at the numbers. Point them at where the reason is likely to be.
        args = json.dumps(review_arguments(step["data"], workspace))
        text += f"\nTo explain why, next call review_themes with {args}."
    return text
