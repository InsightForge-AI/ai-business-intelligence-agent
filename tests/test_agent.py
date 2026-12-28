"""The agent loop, with a scripted model standing in for the real one."""

import httpx
import pytest

from insightforge.agent import Agent
from insightforge.config import Settings
from insightforge.grounding import ungrounded
from insightforge.llm import LLM, LLMError, Reply, ToolCall


class ScriptedLLM(LLM):
    def __init__(self, *replies):
        self.replies, self.is_ollama, self.seen = list(replies), True, []

    def available(self):
        return True

    def chat(self, messages, tools=None):
        self.seen.append([dict(m) for m in messages])
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def call(name, **arguments):
    return Reply("", [ToolCall(name, arguments)])


def run(workspace, question, *replies):
    llm = ScriptedLLM(*replies)
    return Agent(Settings(mode="auto", max_steps=4), llm).ask(question, workspace), llm


def test_model_can_recover_from_a_bad_call(workspace):
    result, llm = run(
        workspace, "Revenue in the west?",
        call("query_data", measure="revenue", filters={"region": "Wst Coast"}),
        call("query_data", measure="revenue", filters={"region": "West"}),
        Reply("It was 63,028 [E2]."),
    )  # fmt: skip
    assert [s["ok"] for s in result["steps"]] == [False, True]
    assert "Values:" in llm.seen[1][-1]["content"]
    assert result["mode"] == "llm" and result["ungrounded"] == []


def test_invented_number_is_sent_back_once(workspace):
    result, llm = run(
        workspace, "Total revenue?", call("query_data", measure="revenue"),
        Reply("Revenue was 999,999 [E1]."), Reply("Revenue was 196,955 [E1]."),
    )  # fmt: skip
    assert "999,999" in llm.seen[-1][-1]["content"]
    assert result["answer"] == "Revenue was 196,955 [E1]."


def test_number_the_model_will_not_fix_is_reported(workspace):
    result, _ = run(
        workspace, "Total revenue?", call("query_data", measure="revenue"),
        Reply("Revenue was 999,999 [E1]."), Reply("It really was 999,999 [E1]."),
    )  # fmt: skip
    assert result["ungrounded"] == ["999,999"]


def test_model_must_look_before_answering(workspace):
    result, llm = run(
        workspace,
        "Total revenue?",
        Reply("Probably a lot."),
        call("query_data", measure="revenue"),
        Reply("196,955 [E1]."),
    )
    # The app searches the documents itself, then lets the model carry on.
    assert "Check with a tool" in llm.seen[1][-1]["content"]
    assert [s["tool"] for s in result["steps"]] == ["search_text", "query_data"]


def test_file_dates_count_as_evidence(workspace):
    result, _ = run(
        workspace, "Revenue in 2019?", call("query_data", period="2019"), Reply("The data starts on 2025-01-01.")
    )
    assert result["ungrounded"] == []


def test_filter_nobody_asked_for_is_challenged(workspace):
    _, llm = run(
        workspace,
        "Total revenue?",
        call("query_data", measure="revenue", filters={"channel": "Online"}),
        call("query_data", measure="revenue", filters={"channel": "all"}),
        Reply("196,955 [E2]."),
    )
    assert "did not mention Online" in llm.seen[1][-1]["content"]
    assert "Warning" not in llm.seen[2][-1]["content"]


def test_counting_uses_the_file_that_was_asked_about(workspace):
    march = {"filters": {"product": "Aurora Kettle"}, "period": "2025-03", "agg": "count"}
    assert workspace.call("query_data", {"measure": "rating", **march})["data"]["file"] == "reviews.csv"
    assert workspace.call("query_data", {"measure": "revenue", **march})["data"]["file"] == "sales.csv"


def test_margin_can_be_asked_for_by_name(workspace):
    data = workspace.call("query_data", {"measure": "profit margin", "period": "2025-Q2"})["data"]
    assert (data["value"], data["unit"]) == (48.22, "%")


def test_period_inside_filters_is_understood(workspace):
    result = workspace.call("query_data", {"measure": "revenue", "filters": {"month": "2025-03"}})
    assert result["data"]["filters"] == {"period": "2025-03"}


def test_endless_tool_use_is_stopped(workspace):
    calls = [call("query_data", measure="revenue", period=f"2025-0{m}") for m in range(1, 5)]
    result, _ = run(workspace, "Total revenue?", *calls, Reply("Done [E1]."))
    assert result["answer"] == "Done [E1]." and len(result["steps"]) == 4


def test_planner_takes_over_when_the_model_fails(workspace):
    result, _ = run(workspace, "What was total revenue?", LLMError("the model took too long to reply"))
    assert result["mode"] == "rules" and "too long" in result["notice"]
    assert result["ungrounded"] == [] and "[E1]" in result["answer"]


def test_unknown_names_are_not_silently_ignored(workspace):
    result = Agent(Settings(mode="rules")).ask("What was revenue in the Antarctica region?", workspace)
    assert "does not include Antarctica" in result["answer"]


@pytest.mark.parametrize(
    ("answer", "bad"),
    [
        ("Up 5.2% to 1.2K in 2025-03 [E1].", []),
        ("Down 5% to 1,234.", []),
        ("Up 7% [E1].", ["7%"]),
        ("The margin was 1,234%.", ["1,234%"]),  # a real number, but not a percentage
        ("It was 1,300 in 2025-04.", ["2025-04", "1,300"]),
        ("1. First point\n2. Second point", []),
    ],
)
def test_grounding(answer, bad):
    assert ungrounded(answer, [{"value": 1234, "change_pct": -5.18, "period": "2025-03"}]) == bad


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_both_model_apis(provider):
    def handler(request):
        arguments = {"measure": "x"} if provider == "ollama" else '{"measure": "x"}'
        message = {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "1", "function": {"name": "query_data", "arguments": arguments}}],
        }
        assert request.url.path == ("/api/chat" if provider == "ollama" else "/v1/chat/completions")
        return httpx.Response(
            200, json={"message": message} if provider == "ollama" else {"choices": [{"message": message}]}
        )

    llm = LLM(Settings(llm_provider=provider, llm_url="http://model/v1" if provider == "openai" else "http://model"))
    llm.http = httpx.Client(base_url=llm.http.base_url, transport=httpx.MockTransport(handler))
    assert llm.chat([]).calls[0].arguments == {"measure": "x"}


def test_unreachable_model_is_reported():
    llm = LLM(Settings(llm_provider="ollama", llm_url="http://127.0.0.1:9"))
    assert not llm.available()
    with pytest.raises(LLMError):
        llm.chat([])
