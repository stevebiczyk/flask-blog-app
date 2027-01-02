import pytest

import app as blog_app
from utils.image_handler import allowed_file, delete_image
from routes.posts import normalize_tags


class TestTagNormalization:
    def test_deduplicates_lowercases_and_trims(self):
        tags, error = normalize_tags([" Python ", "python", "", "  ", "Flask", "FLASK"])
        assert error is None
        assert tags == ["python", "flask"]

    def test_accepts_100_char_tag_and_rejects_101_char_tag(self):
        ok_tags, ok_error = normalize_tags(["a" * 100])
        assert ok_error is None
        assert ok_tags == ["a" * 100]

        bad_tags, bad_error = normalize_tags(["a" * 101])
        assert bad_tags is None
        assert "100" in bad_error

    def test_rejects_non_string_entries(self):
        tags, error = normalize_tags(["python", 123])
        assert tags is None
        assert error is not None


class TestMarkdownSanitization:
    def test_strips_script_tags(self):
        html = str(blog_app.markdown_filter("Hello <script>alert(1)</script> world"))
        assert "<script" not in html.lower()
        assert "alert(1)" not in html
        assert "Hello" in html and "world" in html

    def test_strips_event_handlers(self):
        html = str(blog_app.markdown_filter('<img src="https://example.com/a.png" onerror="alert(1)">'))
        assert "onerror" not in html.lower()

    def test_blocks_javascript_urls_and_sets_rel(self):
        bad = str(blog_app.markdown_filter("[click](javascript:alert(1))"))
        assert "javascript:" not in bad.lower()

        good = str(blog_app.markdown_filter("[docs](https://example.com)"))
        assert 'href="https://example.com"' in good
        assert 'rel="noopener noreferrer"' in good

    def test_empty_markdown_returns_empty_markup(self):
        assert str(blog_app.markdown_filter("")) == ""
        assert str(blog_app.markdown_filter(None)) == ""


class TestReadingTimeAndPagination:
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("", "1 min read"),
            (None, "1 min read"),
            ("word " * 150, "1 min read"),
            ("word " * 201, "2 min read"),
            ("word " * 600, "3 min read"),
        ],
    )
    def test_reading_time_filter(self, text, expected):
        assert blog_app.reading_time_filter(text) == expected

    def test_build_pagination_clamps_page(self):
        p = blog_app.build_pagination(total_count=25, page=99, per_page=10)
        assert p["total_pages"] == 3
        assert p["page"] == 3
        assert p["offset"] == 20
        assert p["has_prev"] is True
        assert p["has_next"] is False

    def test_build_pagination_handles_empty_results(self):
        p = blog_app.build_pagination(total_count=0, page=1, per_page=10)
        assert p["total_pages"] == 1
        assert p["page"] == 1
        assert p["offset"] == 0
        assert p["has_prev"] is False
        assert p["has_next"] is False

    def test_get_pagination_and_sort_sanitizes_query_params(self, flask_app):
        with flask_app.test_request_context("/?page=abc&sort=DROP%20TABLE"):
            page, sort, order_by = blog_app.get_pagination_and_sort()
            assert page == 1
            assert sort == "newest"
            assert order_by == blog_app.SORT_OPTIONS["newest"]

        with flask_app.test_request_context("/?page=-5&sort=popular"):
            page, sort, order_by = blog_app.get_pagination_and_sort()
            assert page == 1
            assert sort == "popular"
            assert order_by == blog_app.SORT_OPTIONS["popular"]


class TestImageHandlerSecurity:
    @pytest.mark.parametrize(
        "filename,expected",
        [
            ("photo.jpg", True),
            ("avatar.PNG", True),
            ("anim.gif", True),
            ("banner.webp", True),
            ("shell.php", False),
            ("script.svg", False),
            ("noext", False),
        ],
    )
    def test_allowed_file(self, filename, expected):
        assert allowed_file(filename) is expected

    @pytest.mark.parametrize(
        "malicious_path",
        [
            "../app.py",
            "style.css",
            "uploads/../style.css",
            "uploads_evil/file.jpg",
            "uploads",
        ],
    )
    def test_delete_image_blocks_paths_outside_uploads(self, flask_app, malicious_path):
        with flask_app.app_context():
            assert delete_image(malicious_path) is False


class TestAuthGuards:
    @pytest.mark.parametrize(
        "path",
        ["/liked-posts", "/create-post", "/edit-post/1", "/drafts", "/settings"],
    )
    def test_protected_pages_redirect_to_login(self, client, path):
        res = client.get(path)
        assert res.status_code == 302
        assert "/login" in res.headers["Location"]

    @pytest.mark.parametrize(
        "method,path,json_body",
        [
            ("GET", "/api/me", None),
            ("GET", "/api/drafts", None),
            ("POST", "/api/posts", {"title": "Hi", "content": "Body"}),
            ("PUT", "/api/posts/1", {"title": "Hi", "content": "Body"}),
            ("DELETE", "/api/posts/1", None),
            ("POST", "/api/posts/1/like", None),
            ("POST", "/api/posts/1/comments", {"content": "Nice"}),
            ("PUT", "/api/comments/1", {"content": "Edit"}),
            ("DELETE", "/api/comments/1", None),
            ("PUT", "/api/profile", {"bio": "Hello"}),
            ("PUT", "/api/account/password", {"current_password": "a", "new_password": "password123"}),
            ("DELETE", "/api/account", {"password": "password123"}),
        ],
    )
    def test_protected_api_endpoints_require_auth(self, client, method, path, json_body):
        res = client.open(path, method=method, json=json_body)
        assert res.status_code == 401


class TestDatabaseErrorResponses:
    @pytest.mark.parametrize("path", ["/", "/search?q=flask"])
    def test_db_unavailability_returns_503_error_page(self, client, monkeypatch, path):
        import psycopg2

        def fail_cursor(commit=False):
            raise psycopg2.OperationalError("connection refused")

        monkeypatch.setattr(blog_app, "db_cursor", fail_cursor)
        res = client.get(path)
        assert res.status_code == 503
        body = res.get_data(as_text=True)
        assert "503" in body
        assert "Service Unavailable" in body

    @pytest.mark.parametrize("path", ["/", "/search?q=flask"])
    def test_unexpected_error_returns_500_error_page(self, client, monkeypatch, path):
        def fail_cursor(commit=False):
            raise RuntimeError("boom")

        monkeypatch.setattr(blog_app, "db_cursor", fail_cursor)
        res = client.get(path)
        assert res.status_code == 500
        body = res.get_data(as_text=True)
        assert "500" in body
        assert "Server Error" in body

    def test_pool_and_interface_errors_return_503(self, client, monkeypatch):
        import psycopg2
        from psycopg2.pool import PoolError

        for exc in (psycopg2.InterfaceError("closed"), PoolError("exhausted")):
            def fail_cursor(commit=False, e=exc):
                raise e

            monkeypatch.setattr(blog_app, "db_cursor", fail_cursor)
            res = client.get("/")
            assert res.status_code == 503

    def test_empty_search_without_query_returns_200(self, client):
        res = client.get("/search")
        assert res.status_code == 200
