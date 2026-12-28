import os
import pathlib
import pytest

# Ensure app.py can import cleanly without a local .env file
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest")

import app as blog_app  # noqa: E402
from db.connection import get_db_connection  # noqa: E402

SCHEMA_PATH = pathlib.Path(__file__).resolve().parent.parent / "schema.sql"


@pytest.fixture(scope="session")
def flask_app():
    blog_app.app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
    )
    return blog_app.app


@pytest.fixture
def client(flask_app):
    return flask_app.test_client()


@pytest.fixture
def test_db(monkeypatch):
    """Connect to TEST_DATABASE_URL, apply schema.sql, and reset tables per test."""
    test_db_url = os.getenv("TEST_DATABASE_URL")
    if not test_db_url:
        pytest.skip("Set TEST_DATABASE_URL to a PostgreSQL database to run integration tests.")

    monkeypatch.setenv("DATABASE_URL", test_db_url)

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
        cur.execute(
            "TRUNCATE TABLE post_tags, tags, likes, comments, posts, users RESTART IDENTITY CASCADE"
        )
        conn.commit()
    finally:
        cur.close()
        conn.close()

    yield test_db_url

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "TRUNCATE TABLE post_tags, tags, likes, comments, posts, users RESTART IDENTITY CASCADE"
        )
        conn.commit()
    finally:
        cur.close()
        conn.close()


@pytest.fixture
def register_and_login():
    """Helper fixture to register and log in a user through the API."""
    def _create(client, username="alice", email="alice@example.com", password="password123"):
        reg = client.post(
            "/api/register",
            json={"username": username, "email": email, "password": password},
        )
        assert reg.status_code == 201, reg.get_json()
        login = client.post(
            "/api/login",
            json={"username": username, "password": password},
        )
        assert login.status_code == 200, login.get_json()
        return reg.get_json()["user"]

    return _create
