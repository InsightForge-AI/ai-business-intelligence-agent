import io
import zipfile

import numpy as np
import pandas as pd
import pytest
from PIL import Image

from insightforge import ingest
from insightforge.accounts import Accounts
from insightforge.agent import Agent
from insightforge.config import Settings
from insightforge.forecast import forecast
from insightforge.store import Store
from insightforge.tools import ToolError, Workspace


def weekly(values):
    return pd.Series(values, index=pd.period_range("2024-01-01", periods=len(values), freq="W"), dtype=float)


def test_model_learns_a_trend_that_simple_guesses_miss():
    result, points = forecast(weekly([100 + 10 * i for i in range(60)]), "week", 4)
    assert result["method"] == "regression model" and result["beats_last_value"]
    assert result["forecast"][-1]["expected"] == pytest.approx(100 + 10 * 63, rel=0.05)
    assert points[-1]["label"] == result["forecast"][-1]["period"]


def test_day_of_week_pattern_is_learned():
    days = pd.period_range("2025-01-01", periods=84, freq="D")
    series = pd.Series([200.0 if d.day_of_week >= 5 else 100.0 for d in days], index=days)
    result, _ = forecast(series, "day", 7)
    assert sorted(round(r["expected"], -1) for r in result["forecast"]) == [100] * 5 + [200] * 2


def test_random_data_gets_an_honest_range():
    noise = np.random.default_rng(1).normal(100, 20, 80)
    result, _ = forecast(weekly(noise), "week", 4)
    assert all(r["high"] - r["low"] > 20 for r in result["forecast"])


def test_too_little_data_is_refused(workspace):
    with pytest.raises(ValueError, match="needs at least 16"):
        forecast(weekly([1] * 10), "week", 4)
    with pytest.raises(ToolError, match="Try a shorter forecast"):
        workspace.call("forecast", {"measure": "revenue", "grain": "month"})
    with pytest.raises(ToolError, match="Only totals"):
        workspace.call("forecast", {"measure": "rating"})


def picture(size=(40, 40)):
    buffer = io.BytesIO()
    Image.new("RGB", size, "blue").save(buffer, "PNG")
    return buffer.getvalue()


def test_image_is_shown_to_the_vision_model(tmp_path):
    store = Store(tmp_path)
    user = Accounts(store.db).guest().id
    store.add(user, "shelf_photo.png", picture())
    seen = []

    def look(path, question):
        seen.append((path.suffix, question))
        return "A blue shelf with 12 kettles."

    result = Agent(Settings(mode="rules")).ask("What does the shelf photo show?", Workspace(store.all(user), look))
    assert result["steps"][0]["tool"] == "look_at_image" and "12 kettles" in result["answer"]
    assert seen[0][0] == ".png" and result["ungrounded"] == []
    assert "look_at_image" not in Workspace(store.all(user)).tools()  # hidden when no vision model is available


def test_hostile_files_are_refused(tmp_path, monkeypatch):
    bomb = tmp_path / "bomb.xlsx"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a", b"0" * 5_000_000)
    monkeypatch.setattr(ingest, "MAX_UNPACKED", 1_000_000)
    with pytest.raises(ingest.IngestError, match="too large once unpacked"):
        ingest.load(bomb)
    image = tmp_path / "big.png"
    image.write_bytes(picture((100, 100)))
    monkeypatch.setattr(ingest, "MAX_PIXELS", 100)
    with pytest.raises(ingest.IngestError, match="too large"):
        ingest.load(image)
