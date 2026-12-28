"""Sign-in, privacy between users, and protection against abuse."""

import io
import sqlite3
import zipfile

import pytest
from fastapi.testclient import TestClient

from insightforge.accounts import Accounts, RateLimiter
from insightforge.api import create_app
from insightforge.config import Settings
from insightforge.database import Database
from insightforge.store import Store

from .conftest import PASSWORD

SALES = b"date,product,revenue\n2025-01-05,Desk,100\n2025-02-05,Chair,250\n"


def upload(browser, name="sales.csv", content=SALES):
    return browser.post("/api/files", files={"file": (name, content)})


def ask(browser, question="What was total revenue?"):
    return browser.post("/api/ask", json={"question": question})


def test_every_data_route_needs_sign_in(app):
    open_routes = {"/api/health", "/api/register", "/api/login", "/api/guest", "/api/logout"}
    checked = 0
    for path, operations in app.openapi()["paths"].items():
        for method in operations:
            if path in open_routes:
                continue
            address = path.replace("{file_id}", "x").replace("{run_id}", "x")
            assert TestClient(app).request(method, address).status_code == 401, f"{method} {path}"
            checked += 1
    assert checked >= 15


def test_users_cannot_reach_each_others_data(sign_up):
    alice, bob = sign_up("alice@example.com"), sign_up("bob@example.com")
    file_id = upload(alice).json()["id"]
    run_id = ask(alice).json()["id"]

    assert bob.get("/api/files").json() == [] and bob.get("/api/runs").json() == []
    assert "350" not in ask(bob).json()["answer"]
    assert bob.delete(f"/api/files/{file_id}").status_code == 404
    assert bob.get(f"/api/runs/{run_id}").status_code == 404
    assert bob.get(f"/api/runs/{run_id}/report").status_code == 404
    assert bob.patch(f"/api/runs/{run_id}", json={"saved": True}).status_code == 404
    assert bob.delete(f"/api/runs/{run_id}").status_code == 404
    bob.delete("/api/runs")
    bob.post("/api/account/delete", json={"password": PASSWORD})

    assert len(alice.get("/api/files").json()) == 1
    assert alice.get(f"/api/runs/{run_id}").json()["saved"] is False


def test_sign_in_and_out(app, sign_up):
    sign_up()
    browser = TestClient(app)
    wrong = browser.post("/api/login", json={"email": "owner@example.com", "password": "not the password"})
    unknown = browser.post("/api/login", json={"email": "nobody@example.com", "password": "not the password"})
    assert wrong.status_code == unknown.status_code == 422 and wrong.json() == unknown.json()
    response = browser.post("/api/login", json={"email": " Owner@Example.com ", "password": PASSWORD})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert browser.get("/api/me").json() == {"email": "owner@example.com", "is_guest": False}
    stolen = dict(browser.cookies)
    browser.post("/api/logout")
    assert TestClient(app, cookies=stolen).get("/api/me").status_code == 401


@pytest.mark.parametrize(("email", "password"), [("not-an-email", PASSWORD), ("a@example.com", "short")])
def test_bad_registrations(app, email, password):
    assert TestClient(app).post("/api/register", json={"email": email, "password": password}).status_code == 422


def test_an_email_can_only_be_used_once(app, sign_up):
    sign_up()
    again = TestClient(app).post("/api/register", json={"email": "OWNER@example.com", "password": PASSWORD})
    assert again.status_code == 422 and "already" in again.json()["detail"]


def test_secrets_are_not_stored_in_readable_form(tmp_path, client):
    token = client.cookies["insightforge_session"]
    with sqlite3.connect(tmp_path / "insightforge.db") as db:
        dump = "\n".join(db.iterdump())
    assert PASSWORD not in dump and token not in dump


def test_changing_the_password_signs_out_other_devices(app, client):
    other = TestClient(app)
    other.post("/api/login", json={"email": "owner@example.com", "password": PASSWORD})
    change = {"current": "wrong password", "new": "a brand new password"}
    assert client.post("/api/account/password", json=change).status_code == 422
    assert client.post("/api/account/password", json={**change, "current": PASSWORD}).status_code == 200
    assert client.get("/api/me").status_code == 200
    assert other.get("/api/me").status_code == 401


def test_guest_gets_samples_but_cannot_upload(app):
    guest, other = TestClient(app), TestClient(app)
    assert guest.post("/api/guest").json()["is_guest"] and other.post("/api/guest").status_code == 201
    names = {f["name"] for f in guest.get("/api/files").json()}
    assert {"sales.csv", "reviews.csv"} <= names
    assert upload(guest).status_code == 403
    ask(guest)
    assert other.get("/api/runs").json() == []


def test_old_guests_are_removed(app, tmp_path):
    TestClient(app).post("/api/guest")
    with sqlite3.connect(tmp_path / "insightforge.db") as db:
        db.execute("UPDATE users SET created = '2020-01-01T00:00:00+00:00'")
    before = set((tmp_path / "files").iterdir())
    TestClient(app).post("/api/guest")
    assert before.isdisjoint((tmp_path / "files").iterdir())


def test_history_save_search_report_and_clear(client):
    upload(client)
    keep, drop = ask(client).json(), ask(client, "Which product has the highest revenue?").json()
    assert client.get("/api/report").status_code == 404
    assert client.patch(f"/api/runs/{keep['id']}", json={"saved": True}).status_code == 204
    assert [r["id"] for r in client.get("/api/runs?saved=true").json()] == [keep["id"]]
    assert [r["id"] for r in client.get("/api/runs?search=highest").json()] == [drop["id"]]
    assert client.get("/api/runs", params={"search": "h%st"}).json() == []
    text = client.get("/api/report").text
    assert "What was total revenue?" in text and "350" in text and "highest" not in text
    assert client.delete("/api/runs").json() == {"deleted": 1}
    assert [r["id"] for r in client.get("/api/runs").json()] == [keep["id"]]


def test_export_then_delete_everything(client, tmp_path):
    upload(client)
    ask(client)
    with zipfile.ZipFile(io.BytesIO(client.get("/api/account/export").content)) as archive:
        assert archive.read("files/01-sales.csv") == SALES
        assert "350" in archive.read("history.json").decode()
    assert client.post("/api/account/delete", json={"password": "wrong"}).status_code == 422
    assert client.post("/api/account/delete", json={"password": PASSWORD}).status_code == 204
    assert client.get("/api/me").status_code == 401
    assert list((tmp_path / "files").iterdir()) == []
    with sqlite3.connect(tmp_path / "insightforge.db") as db:
        assert [
            db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("users", "files", "runs", "sessions")
        ] == [0] * 4


def test_other_sites_cannot_act_for_a_user(client):
    assert client.post("/api/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/me").status_code == 200
    assert client.post("/api/logout", headers={"Origin": "http://testserver"}).status_code == 204


def test_password_guessing_is_slowed(app, sign_up):
    sign_up()
    attempt = {"email": "owner@example.com", "password": "guess guess"}
    codes = [TestClient(app).post("/api/login", json=attempt).status_code for _ in range(11)]
    assert codes == [422] * 10 + [429]


def test_limits_on_files_and_questions(tmp_path):
    settings = Settings(mode="rules", data_dir=tmp_path, max_files=1, questions_per_day=1)
    browser = TestClient(create_app(settings))
    browser.post("/api/register", json={"email": "a@example.com", "password": PASSWORD})
    assert upload(browser).status_code == 201
    assert "up to 1 files" in upload(browser).json()["detail"]
    assert len(list((tmp_path / "files").iterdir())) == 1
    assert [ask(browser).status_code, ask(browser).status_code] == [200, 429]


def test_rate_limit_window_moves_on(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("insightforge.accounts.time.monotonic", lambda: clock[0])
    limiter = RateLimiter()
    assert [limiter.allow("k", 2, 60) for _ in range(3)] == [True, True, False]
    clock[0] += 61
    assert limiter.allow("k", 2, 60)


def test_forwarded_address_counts_only_behind_a_proxy(tmp_path):
    def codes(hops):
        app = create_app(Settings(mode="rules", data_dir=tmp_path / str(hops), proxy_hops=hops, signups=True))
        bad = {"email": "x", "password": PASSWORD}
        return [
            TestClient(app).post("/api/register", json=bad, headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code
            for i in range(11)
        ]

    assert codes(0)[-1] == 429  # a made-up header does not avoid the limit
    assert codes(1)[-1] == 422  # real visitors behind a proxy are counted separately


def test_secure_cookie_behind_https_proxy(tmp_path):
    browser = TestClient(create_app(Settings(mode="rules", data_dir=tmp_path, proxy_hops=1)))
    response = browser.post(
        "/api/register", json={"email": "a@example.com", "password": PASSWORD}, headers={"X-Forwarded-Proto": "https"}
    )
    assert "secure" in response.headers["set-cookie"].lower()


def test_sign_ups_can_be_closed(tmp_path):
    browser = TestClient(create_app(Settings(mode="rules", data_dir=tmp_path, signups=False)))
    assert browser.post("/api/register", json={"email": "a@example.com", "password": PASSWORD}).status_code == 403


def test_version_1_data_goes_to_the_first_real_account(tmp_path):
    with sqlite3.connect(tmp_path / "insightforge.db") as db:
        db.execute("CREATE TABLE files (id TEXT PRIMARY KEY, name TEXT, size INT, created TEXT)")
        db.execute("CREATE TABLE runs (id TEXT PRIMARY KEY, created TEXT, question TEXT, result TEXT)")
        file_id = "0f8fad5b-d9cb-469f-a165-70867728950e"
        db.execute("INSERT INTO files VALUES (?, 'old.csv', 10, '2025-01-01')", (file_id,))
    store = Store(tmp_path)
    (store.files / f"{file_id}.csv").write_bytes(SALES)
    accounts = Accounts(Database(tmp_path / "insightforge.db"))
    guest, first, second = (
        accounts.guest(),
        accounts.register("a@b.co", PASSWORD),
        accounts.register("c@d.co", PASSWORD),
    )
    assert [len(store.all(u.id)) for u in (guest, first, second)] == [0, 1, 0]


def test_page_has_a_content_policy(client):
    assert "default-src 'self'" in client.get("/").headers["content-security-policy"]
    assert client.get("/api/me").headers["cache-control"] == "no-store"
