import pandas as pd
import pytest

from insightforge import analytics, ingest, periods, reviews, schema
from insightforge.tools import ToolError


def test_messy_table_is_cleaned():
    raw = {
        "When": ["2025-01-31", "2025-02-28"],
        "Total": ["(1,000.00)", "€2,500"],
        "Order ID": [1, 2],
        "Blank": [None, None],
    }
    df = ingest.clean_table(pd.DataFrame(raw))
    assert df["Total"].tolist() == [-1000, 2500]
    assert "Blank" not in df
    found = schema.infer(df)
    assert found.measures == ["Total"]  # the order ID is a number but not a measure


def test_day_first_dates_are_recognised():
    df = ingest.clean_table(pd.DataFrame({"date": ["03/01/2025", "25/01/2025"], "x": [1, 2]}))
    assert df["date"].dt.month.tolist() == [1, 1]


def test_schema_of_sales_and_reviews(workspace):
    sales, feedback = workspace.tables[0].schema, workspace.reviews[0].schema
    assert (sales.date, sales.primary) == ("date", "revenue")
    assert sales.dimensions == ["product", "region", "channel"]
    assert (feedback.text, feedback.rating) == ("review", "rating")


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("2025-03", "2025-03-01", "2025-04-01"),
        ("2025-Q4", "2025-10-01", "2026-01-01"),
        ("March 2025", "2025-03-01", "2025-04-01"),
        ("2025-03-01..2025-03-15", "2025-03-01", "2025-03-16"),
    ],
)
def test_periods(text, start, end):
    period = periods.parse(text)
    assert (period.start, period.end) == (pd.Timestamp(start), pd.Timestamp(end))


def test_previous_period_crosses_the_year():
    assert periods.parse("2025-01").previous().label == "2024-12"
    assert periods.parse("2025-03-08..2025-03-14").previous().label == "2025-03-01..2025-03-07"


def test_bad_period_is_explained():
    with pytest.raises(ValueError, match="is not a period"):
        periods.parse("the good old days")


def test_compare_finds_the_segment_that_moved_not_the_biggest_one():
    rows = []
    for month, small in (("2025-01-10", 100), ("2025-02-10", 10)):
        rows += [
            (month, "Big", "N", 1000),
            (month, "Big", "S", 1000),
            (month, "Small", "N", 100),
            (month, "Small", "S", small),
        ]
    df = ingest.clean_table(pd.DataFrame(rows, columns=["date", "product", "region", "revenue"]))
    result = analytics.compare(
        df,
        schema.infer(df),
        "revenue",
        "sum",
        periods.parse("2025-01"),
        periods.parse("2025-02"),
        ["product", "region"],
    )
    assert result["change"] == -90
    names = {result["main_driver"]["segment"], result["main_driver"]["mostly_in"]["segment"]}
    assert names == {"Small", "S"}


def test_uniform_change_has_no_main_driver():
    rows = [("2025-01-10", p, 100) for p in "AB"] + [("2025-02-10", p, 50) for p in "AB"]
    df = ingest.clean_table(pd.DataFrame(rows, columns=["date", "product", "revenue"]))
    result = analytics.compare(
        df, schema.infer(df), "revenue", "sum", periods.parse("2025-01"), periods.parse("2025-02"), ["product"]
    )
    assert "main_driver" not in result


def test_quiet_months_count_as_zero():
    df = ingest.clean_table(pd.DataFrame({"date": ["2025-01-05", "2025-03-05"], "revenue": [10, 20]}))
    groups = analytics.aggregate(df, schema.infer(df), "revenue", "sum", "month")["groups"]
    assert [g["value"] for g in groups] == [10, 0, 20]


def test_anomaly_is_found_and_partial_weeks_are_ignored():
    days = pd.date_range("2025-01-08", "2025-04-02")  # starts and ends mid-week
    df = pd.DataFrame({"date": days, "revenue": [100.0 + i % 3 for i in range(len(days))]})
    df.loc[df["date"].between("2025-02-10", "2025-02-16"), "revenue"] = 500
    result, _ = analytics.anomalies(df, schema.infer(df), "revenue", "sum", "week")
    assert [(a["period"], a["kind"]) for a in result["anomalies"]] == [("2025-02-10", "spike")]


def test_star_rating_beats_wording():
    assert reviews.sentiment("This is great, just great.", 1) == "negative"
    assert reviews.sentiment("Horrible, awful product", None) == "negative"


def test_search_ranks_the_right_passage_first():
    passages = [{"text": "Shipping takes three days."}, {"text": "Refunds are possible within 45 days."}]
    assert reviews.search("refund", passages)[0]["text"].startswith("Refunds")
    assert reviews.search("zebra", passages) == []


def test_tools_forgive_names_but_not_unknown_values(workspace):
    result = workspace.call("query_data", {"measure": "Sales", "filters": {"Regions": "west"}, "group_by": "null"})
    assert result["data"]["metric"] == "total revenue" and result["data"]["filters"] == {"region": "West"}
    with pytest.raises(ToolError, match="Values: .*West"):
        workspace.call("query_data", {"filters": {"region": "Antarctica"}})
    with pytest.raises(ToolError, match="covers 2025-01-01 to 2025-06-30"):
        workspace.call("query_data", {"measure": "revenue", "period": "2019"})
    with pytest.raises(ToolError, match="Invalid arguments"):
        workspace.call("compare_periods", {})
    with pytest.raises(ToolError, match="no tool"):
        workspace.call("drop_table", {})
