def test_auth_lifecycle_and_public_users_hides_email(client, test_db, register_and_login):
    # Validation errors
    bad_pw = client.post(
        "/api/register",
        json={"username": "bob", "email": "bob@example.com", "password": "short"},
    )
    assert bad_pw.status_code == 400

    bad_email = client.post(
        "/api/register",
        json={"username": "bob", "email": "not-an-email", "password": "password123"},
    )
    assert bad_email.status_code == 400

    # Successful registration & login
    user = register_and_login(client, "alice", "alice@example.com", "password123")
    assert user["username"] == "alice"

    # Duplicate registration returns 409 Conflict
    dup = client.post(
        "/api/register",
        json={"username": "alice", "email": "alice2@example.com", "password": "password123"},
    )
    assert dup.status_code == 409

    # Public /api/users must never expose email addresses
    public_users = client.get("/api/users")
    assert public_users.status_code == 200
    for u in public_users.get_json()["users"]:
        assert "email" not in u

    # Update profile bio & email
    upd = client.put("/api/profile", json={"email": "newalice@example.com", "bio": "Flask writer"})
    assert upd.status_code == 200
    assert upd.get_json()["user"]["bio"] == "Flask writer"

    # Change password
    wrong_pw = client.put(
        "/api/account/password",
        json={"current_password": "wrong", "new_password": "newpassword123"},
    )
    assert wrong_pw.status_code == 401

    ok_pw = client.put(
        "/api/account/password",
        json={"current_password": "password123", "new_password": "newpassword123"},
    )
    assert ok_pw.status_code == 200

    # Logout and re-login with new password
    client.post("/api/logout")
    relogin = client.post("/api/login", json={"username": "alice", "password": "newpassword123"})
    assert relogin.status_code == 200

    # Delete account requires matching password
    bad_del = client.delete("/api/account", json={"password": "wrong"})
    assert bad_del.status_code == 401

    ok_del = client.delete("/api/account", json={"password": "newpassword123"})
    assert ok_del.status_code == 200
    assert client.get("/api/me").status_code == 401


def test_post_crud_tag_preservation_and_ownership(flask_app, client, test_db, register_and_login):
    register_and_login(client, "alice", "alice@example.com", "password123")

    created = client.post(
        "/api/posts",
        json={"title": "Hello Flask", "content": "Post body", "tags": ["Python", "Flask"]},
    )
    assert created.status_code == 201
    post_id = created.get_json()["post"]["id"]

    # Omitting or blanking content must fail with 400 and leave existing content intact (Bug 1)
    assert client.put(f"/api/posts/{post_id}", json={"title": "Title Only"}).status_code == 400
    assert client.put(f"/api/posts/{post_id}", json={"title": "Title Only", "content": "   "}).status_code == 400
    assert client.put(f"/api/posts/{post_id}", json={"title": "Title Only", "content": None}).status_code == 400
    assert (
        client.put(
            f"/api/posts/{post_id}",
            data={"title": "Title Only"},
            content_type="multipart/form-data",
        ).status_code
        == 400
    )
    assert (
        client.put(
            f"/api/posts/{post_id}",
            data={"title": "Title Only", "content": "   "},
            content_type="multipart/form-data",
        ).status_code
        == 400
    )
    unchanged = client.get(f"/api/posts/{post_id}").get_json()["post"]
    assert unchanged["title"] == "Hello Flask"
    assert unchanged["content"] == "Post body"

    # Omitting tags on PUT must preserve existing tags (Phase 1 regression)
    upd_no_tags = client.put(
        f"/api/posts/{post_id}",
        json={"title": "Hello Flask v2", "content": "Updated body"},
    )
    assert upd_no_tags.status_code == 200
    assert set(upd_no_tags.get_json()["post"]["tags"]) == {"flask", "python"}

    # Explicitly sending empty tags clears them
    upd_clear = client.put(
        f"/api/posts/{post_id}",
        json={"title": "Hello Flask v3", "content": "Updated body", "tags": []},
    )
    assert upd_clear.status_code == 200
    assert upd_clear.get_json()["post"]["tags"] == []

    # Second user cannot edit or delete Alice's post
    bob_client = flask_app.test_client()
    register_and_login(bob_client, "bob", "bob@example.com", "password123")

    assert bob_client.put(f"/api/posts/{post_id}", json={"title": "Hack", "content": "Nope"}).status_code == 403
    assert bob_client.delete(f"/api/posts/{post_id}").status_code == 403

    # Alice can delete her own post
    assert client.delete(f"/api/posts/{post_id}").status_code == 200
    assert client.get(f"/api/posts/{post_id}").status_code == 404


def test_like_unlike_toggle_and_liked_posts_count(flask_app, client, test_db, register_and_login):
    register_and_login(client, "alice", "alice@example.com", "password123")
    post_id = client.post(
        "/api/posts",
        json={"title": "Likeable", "content": "Content"},
    ).get_json()["post"]["id"]

    # Like -> count 1
    liked = client.post(f"/api/posts/{post_id}/like")
    assert liked.status_code == 200
    assert liked.get_json()["liked"] is True
    assert liked.get_json()["like_count"] == 1

    # Unlike -> count 0 (Phase 1 regression)
    unliked = client.post(f"/api/posts/{post_id}/like")
    assert unliked.status_code == 200
    assert unliked.get_json()["liked"] is False
    assert unliked.get_json()["like_count"] == 0

    # Two users like the post -> /liked-posts must report 2, not 1 (Phase 1 regression)
    client.post(f"/api/posts/{post_id}/like")
    bob_client = flask_app.test_client()
    register_and_login(bob_client, "bob", "bob@example.com", "password123")
    bob_client.post(f"/api/posts/{post_id}/like")

    page = client.get("/liked-posts")
    assert page.status_code == 200
    assert "❤️ 2" in page.get_data(as_text=True)


def test_comments_crud_and_authorization(flask_app, client, test_db, register_and_login):
    alice = register_and_login(client, "alice", "alice@example.com", "password123")
    post_id = client.post(
        "/api/posts",
        json={"title": "Commentable", "content": "Body"},
    ).get_json()["post"]["id"]

    # Blank comment rejected
    assert client.post(f"/api/posts/{post_id}/comments", json={"content": "   "}).status_code == 400

    # Create comment
    c = client.post(f"/api/posts/{post_id}/comments", json={"content": "First!"})
    assert c.status_code == 201
    comment_id = c.get_json()["comment"]["id"]

    # GET includes user_id
    listed = client.get(f"/api/posts/{post_id}/comments")
    assert listed.status_code == 200
    assert listed.get_json()["comments"][0]["user_id"] == alice["id"]

    # Bob cannot edit or delete Alice's comment
    bob_client = flask_app.test_client()
    register_and_login(bob_client, "bob", "bob@example.com", "password123")
    assert bob_client.put(f"/api/comments/{comment_id}", json={"content": "Nope"}).status_code == 403
    assert bob_client.delete(f"/api/comments/{comment_id}").status_code == 403

    # Alice can edit and delete
    assert client.put(f"/api/comments/{comment_id}", json={"content": "Edited!"}).status_code == 200
    assert client.delete(f"/api/comments/{comment_id}").status_code == 200
    assert client.get(f"/api/posts/{post_id}/comments").get_json()["comments"] == []


def test_search_tags_drafts_and_xss_regression(flask_app, client, test_db, register_and_login):
    register_and_login(client, "alice", "alice@example.com", "password123")

    # Empty search API returns 'query': '' key (Phase 1 regression)
    empty = client.get("/api/posts/search")
    assert empty.status_code == 200
    assert empty.get_json()["query"] == ""

    # Create published post with potential XSS and a tag
    pub = client.post(
        "/api/posts",
        json={
            "title": "PostgreSQL Guide",
            "content": "Safe <script>alert('xss')</script> guide",
            "tags": ["database", "postgres"],
        },
    ).get_json()["post"]

    # Search finds by title, content, tag, and author
    for term in ("PostgreSQL", "guide", "database", "alice"):
        res = client.get(f"/api/posts/search?q={term}")
        assert res.status_code == 200
        assert res.get_json()["count"] == 1

    # Stored XSS is stripped on rendered /post/<id>
    detail = client.get(f"/post/{pub['id']}")
    assert detail.status_code == 200
    assert "<script>alert('xss')</script>" not in detail.get_data(as_text=True)

    # Draft is isolated from other users until published
    draft = client.post(
        "/api/posts",
        json={"title": "Secret Draft", "content": "Hidden", "tags": ["secret"], "is_draft": True},
    ).get_json()["post"]

    bob_client = flask_app.test_client()
    register_and_login(bob_client, "bob", "bob@example.com", "password123")

    assert bob_client.get(f"/api/posts/{draft['id']}").status_code == 404
    assert bob_client.get(f"/post/{draft['id']}").status_code == 404
    assert bob_client.get("/api/posts/search?q=Secret").get_json()["count"] == 0
    assert bob_client.post(f"/api/posts/{draft['id']}/like").status_code == 404
    assert bob_client.post(f"/api/posts/{draft['id']}/comments", json={"content": "hi"}).status_code == 404

    # Author sees draft and can publish it
    assert len(client.get("/api/drafts").get_json()["posts"]) == 1
    assert client.put(f"/api/posts/{draft['id']}", json={"is_draft": False}).status_code == 200
    assert bob_client.get(f"/api/posts/{draft['id']}").status_code == 200

    # Tag page renders cleanly (Phase 1 duplicate template regression)
    tags = client.get("/api/tags?q=data").get_json()["tags"]
    assert tags and tags[0]["name"] == "database"
    assert client.get(f"/tags/{tags[0]['id']}").status_code == 200


def test_csrf_protection_enforced(flask_app):
    prev = flask_app.config["WTF_CSRF_ENABLED"]
    flask_app.config["WTF_CSRF_ENABLED"] = True
    try:
        csrf_client = flask_app.test_client()
        res = csrf_client.post("/api/login", json={"username": "alice", "password": "password123"})
        assert res.status_code == 400
        assert "csrf" in res.get_json()["error"].lower()
    finally:
        flask_app.config["WTF_CSRF_ENABLED"] = prev


def test_remove_cover_image_requires_real_boolean(flask_app, client, test_db, register_and_login):
    import io
    import os
    from PIL import Image

    register_and_login(client, "alice", "alice@example.com", "password123")

    img_buf = io.BytesIO()
    Image.new("RGB", (20, 20), (100, 150, 200)).save(img_buf, format="PNG")
    img_buf.seek(0)

    created = client.post(
        "/api/posts",
        data={
            "title": "With Cover",
            "content": "Initial body",
            "cover_image": (img_buf, "cover.png"),
        },
        content_type="multipart/form-data",
    )
    assert created.status_code == 201
    post = created.get_json()["post"]
    post_id = post["id"]
    cover_path = post["cover_image"]
    assert cover_path is not None
    full_path = os.path.join(flask_app.root_path, "static", cover_path)
    assert os.path.isfile(full_path)

    # Non-boolean values must be rejected with 400 without deleting the cover image
    for bad_value in ("false", "true", 1, 0, None, []):
        res = client.put(
            f"/api/posts/{post_id}",
            json={"title": "With Cover", "content": "Initial body", "remove_cover_image": bad_value},
        )
        assert res.status_code == 400
        assert os.path.isfile(full_path)

    # Omitted value keeps the cover image
    omitted = client.put(
        f"/api/posts/{post_id}",
        json={"title": "With Cover", "content": "Updated body"},
    )
    assert omitted.status_code == 200
    assert omitted.get_json()["post"]["cover_image"] == cover_path
    assert os.path.isfile(full_path)

    # Boolean False keeps the cover image
    false_res = client.put(
        f"/api/posts/{post_id}",
        json={"title": "With Cover", "content": "Updated body 2", "remove_cover_image": False},
    )
    assert false_res.status_code == 200
    assert false_res.get_json()["post"]["cover_image"] == cover_path
    assert os.path.isfile(full_path)

    # Boolean True deletes the cover image
    true_res = client.put(
        f"/api/posts/{post_id}",
        json={"title": "With Cover", "content": "Updated body 3", "remove_cover_image": True},
    )
    assert true_res.status_code == 200
    assert true_res.get_json()["post"]["cover_image"] is None
    assert not os.path.exists(full_path)


def test_is_draft_requires_real_boolean(client, test_db, register_and_login):
    register_and_login(client, "alice", "alice@example.com", "password123")

    # Non-boolean is_draft values must be rejected with 400 on create
    for bad_value in ("false", "true", 1, 0, None, []):
        res = client.post(
            "/api/posts",
            json={"title": "Bad Draft", "content": "Body", "is_draft": bad_value},
        )
        assert res.status_code == 400

    # Omitted defaults to False (published)
    created = client.post("/api/posts", json={"title": "Published", "content": "Body"})
    assert created.status_code == 201
    post = created.get_json()["post"]
    assert post["is_draft"] is False
    post_id = post["id"]

    # Non-boolean is_draft values must be rejected with 400 on update (both full and toggle-only)
    for bad_value in ("false", "true", 1, 0, None, []):
        assert client.put(f"/api/posts/{post_id}", json={"is_draft": bad_value}).status_code == 400
        assert (
            client.put(
                f"/api/posts/{post_id}",
                json={"title": "Published", "content": "Body", "is_draft": bad_value},
            ).status_code
            == 400
        )

    # Original post stays published
    assert client.get(f"/api/posts/{post_id}").get_json()["post"]["is_draft"] is False

    # Actual booleans toggle cleanly
    to_draft = client.put(f"/api/posts/{post_id}", json={"is_draft": True})
    assert to_draft.status_code == 200
    assert to_draft.get_json()["post"]["is_draft"] is True

    to_pub = client.put(f"/api/posts/{post_id}", json={"is_draft": False})
    assert to_pub.status_code == 200
    assert to_pub.get_json()["post"]["is_draft"] is False


def test_get_user_liked_posts_ordering(client, test_db, register_and_login):
    import time

    alice = register_and_login(client, "alice", "alice@example.com", "password123")

    first_id = client.post("/api/posts", json={"title": "First", "content": "A"}).get_json()["post"]["id"]
    second_id = client.post("/api/posts", json={"title": "Second", "content": "B"}).get_json()["post"]["id"]
    third_id = client.post("/api/posts", json={"title": "Third", "content": "C"}).get_json()["post"]["id"]

    # Like in a different order than publication: third, then first, then second
    assert client.post(f"/api/posts/{third_id}/like").status_code == 200
    time.sleep(0.02)
    assert client.post(f"/api/posts/{first_id}/like").status_code == 200
    time.sleep(0.02)
    assert client.post(f"/api/posts/{second_id}/like").status_code == 200

    res = client.get(f"/api/users/{alice['id']}/liked-posts")
    assert res.status_code == 200
    data = res.get_json()
    assert data["count"] == 3
    assert [p["id"] for p in data["posts"]] == [second_id, first_id, third_id]


def test_get_user_liked_posts_hides_drafts_from_other_viewers(flask_app, client, test_db, register_and_login):
    alice = register_and_login(client, "alice", "alice@example.com", "password123")

    pub_id = client.post("/api/posts", json={"title": "Public", "content": "P"}).get_json()["post"]["id"]
    draft_id = client.post(
        "/api/posts",
        json={"title": "Private Draft", "content": "Secret", "is_draft": True},
    ).get_json()["post"]["id"]

    assert client.post(f"/api/posts/{pub_id}/like").status_code == 200
    assert client.post(f"/api/posts/{draft_id}/like").status_code == 200

    # Author sees both
    alice_res = client.get(f"/api/users/{alice['id']}/liked-posts").get_json()
    assert {p["id"] for p in alice_res["posts"]} == {pub_id, draft_id}

    # Logged-out viewer only sees published post
    anon_res = flask_app.test_client().get(f"/api/users/{alice['id']}/liked-posts").get_json()
    assert [p["id"] for p in anon_res["posts"]] == [pub_id]

    # Another logged-in user only sees published post
    bob_client = flask_app.test_client()
    register_and_login(bob_client, "bob", "bob@example.com", "password123")
    bob_res = bob_client.get(f"/api/users/{alice['id']}/liked-posts").get_json()
    assert [p["id"] for p in bob_res["posts"]] == [pub_id]


def test_tag_normalization_and_length_validation(client, test_db, register_and_login):
    register_and_login(client, "alice", "alice@example.com", "password123")

    # 101-character tag rejected with 400 on create
    too_long = client.post(
        "/api/posts",
        json={"title": "Bad Tag", "content": "Body", "tags": ["x" * 101]},
    )
    assert too_long.status_code == 400

    # Mixed-case, whitespace, empty, and duplicate tags normalize to ['python', 'flask']
    created = client.post(
        "/api/posts",
        json={
            "title": "Normalized Tags",
            "content": "Body",
            "tags": [" Python ", "python", "", "   ", "Flask", "FLASK"],
        },
    )
    assert created.status_code == 201
    post = created.get_json()["post"]
    assert post["tags"] == ["python", "flask"]
    post_id = post["id"]

    # Stored tags in /api/tags match normalized set
    all_tags = {t["name"] for t in client.get("/api/tags").get_json()["tags"]}
    assert all_tags == {"python", "flask"}

    # 101-character tag rejected with 400 on update
    bad_upd = client.put(
        f"/api/posts/{post_id}",
        json={"title": "Normalized Tags", "content": "Body", "tags": ["y" * 101]},
    )
    assert bad_upd.status_code == 400

    # Mixed-case/duplicate tags normalize cleanly on update too
    ok_upd = client.put(
        f"/api/posts/{post_id}",
        json={"title": "Normalized Tags", "content": "Body", "tags": ["Python", "python", "Flask", "FLASK"]},
    )
    assert ok_upd.status_code == 200
    assert ok_upd.get_json()["post"]["tags"] == ["python", "flask"]


def test_password_72_byte_limit_ascii_and_unicode(client, test_db):
    # 72-byte ASCII password succeeds on register and login; 73-byte fails cleanly
    pw_72_ascii = "a" * 72
    pw_73_ascii = "a" * 73

    assert (
        client.post(
            "/api/register",
            json={"username": "ascii73", "email": "ascii73@example.com", "password": pw_73_ascii},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/register",
            json={"username": "ascii72", "email": "ascii72@example.com", "password": pw_72_ascii},
        ).status_code
        == 201
    )
    assert client.post("/api/login", json={"username": "ascii72", "password": pw_73_ascii}).status_code == 401
    assert client.post("/api/login", json={"username": "ascii72", "password": pw_72_ascii}).status_code == 200

    # Change password and delete account also reject 73-byte passwords cleanly (no 500)
    assert (
        client.put(
            "/api/account/password",
            json={"current_password": pw_72_ascii, "new_password": pw_73_ascii},
        ).status_code
        == 400
    )
    assert (
        client.put(
            "/api/account/password",
            json={"current_password": pw_73_ascii, "new_password": "newpassword123"},
        ).status_code
        == 401
    )
    assert client.delete("/api/account", json={"password": pw_73_ascii}).status_code == 401

    # Multi-byte Unicode: 'é' is 2 UTF-8 bytes (36 chars = 72 bytes, 37 chars = 74 bytes)
    pw_72_utf8 = "é" * 36
    pw_73_utf8 = "é" * 36 + "x"
    assert len(pw_72_utf8.encode("utf-8")) == 72
    assert len(pw_73_utf8.encode("utf-8")) == 73

    assert (
        client.post(
            "/api/register",
            json={"username": "utf8_73", "email": "utf8_73@example.com", "password": pw_73_utf8},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/register",
            json={"username": "utf8_72", "email": "utf8_72@example.com", "password": pw_72_utf8},
        ).status_code
        == 201
    )
    assert client.post("/api/login", json={"username": "utf8_72", "password": pw_73_utf8}).status_code == 401
    assert client.post("/api/login", json={"username": "utf8_72", "password": pw_72_utf8}).status_code == 200
