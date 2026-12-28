import pytest
from fastapi.testclient import TestClient

from insightforge.api import SAMPLES, create_app
from insightforge.config import Settings
from insightforge.store import Store
from insightforge.tools import Workspace


@pytest.fixture(scope="session")
def workspace(tmp_path_factory):
    store = Store(tmp_path_factory.mktemp("data"))
    for name in ("sales.csv", "reviews.csv", "policy.docx"):
        store.add(name, (SAMPLES / name).read_bytes())
    return Workspace(store.all())


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(Settings(mode="rules", data_dir=tmp_path)))
