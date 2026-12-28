import pytest
from fastapi.testclient import TestClient

from insightforge.accounts import Accounts
from insightforge.api import SAMPLES, create_app
from insightforge.config import Settings
from insightforge.store import Store
from insightforge.tools import Workspace

PASSWORD = "correct horse battery"


@pytest.fixture(scope="session")
def workspace(tmp_path_factory):
    store = Store(tmp_path_factory.mktemp("data"))
    user = Accounts(store.db).guest().id
    for name in ("sales.csv", "reviews.csv", "policy.docx"):
        store.add(user, name, (SAMPLES / name).read_bytes())
    return Workspace(store.all(user))


@pytest.fixture
def app(tmp_path):
    return create_app(Settings(mode="rules", data_dir=tmp_path))


@pytest.fixture
def sign_up(app):
    """Create an account and return a browser signed in to it."""

    def create(email="owner@example.com"):
        browser = TestClient(app)
        assert browser.post("/api/register", json={"email": email, "password": PASSWORD}).status_code == 201
        return browser

    return create


@pytest.fixture
def client(sign_up):
    return sign_up()
