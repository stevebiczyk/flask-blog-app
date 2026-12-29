# Flask Blog App

A full-featured blog application built with Flask, PostgreSQL, Jinja2, and Markdown.

## Features

- **Accounts & Profiles**: Registration (bcrypt password hashing), login/logout, editable email and bio, profile picture upload (400×400 center-cropped), password change, and password-confirmed account deletion.
- **Posts & Drafts**: Create, edit, and delete posts with a Markdown editor (SimpleMDE), optional cover image upload/replace/remove (resized up to 1200×1200), reading-time estimates, updated timestamps, draft/publish toggling, dedicated `/drafts` page, and browser `localStorage` autosave.
- **Discovery**: Pagination and sorting (`newest`, `popular`, `discussed`) across the homepage, search, tag pages, and user profiles. Search matches titles, content, tags, and authors. Tag autocomplete on post creation and editing.
- **Engagement**: Dedicated `/post/<id>` detail page, like/unlike toggling, `/liked-posts`, and full comment CRUD (create, inline edit, delete) with toast notifications and confirmation modals.
- **Security**: Sanitized Markdown (`nh3` + `Markup`), DOM-safe status messages (no `innerHTML`), Flask-WTF CSRF protection on all state-changing requests, `HttpOnly`/`SameSite=Lax` cookies, HTTPS `SESSION_COOKIE_SECURE` in production, `MAX_CONTENT_LENGTH` upload caps, path-containment checks on image deletion, and custom error pages.
- **UI**: Responsive layout with mobile menu, light/dark mode toggle, and Pygments syntax highlighting for fenced code blocks.

## Tech Stack

- **Backend**: Python, Flask 3, Flask-WTF, psycopg2 (`ThreadedConnectionPool`), bcrypt, Markdown, nh3, Pygments, Pillow, Gunicorn
- **Database**: PostgreSQL
- **Frontend**: Jinja2 templates, vanilla JS, CSS variables, SimpleMDE

## Project Layout

```text
app.py                  # App config, security middleware, page routes, template filters
db/connection.py        # PostgreSQL ThreadedConnectionPool and db_cursor() context manager
routes/                 # REST API blueprints (/api/*)
  users.py
  posts.py
  comments.py
  likes.py
  tags.py
utils/image_handler.py  # Safe image validation, EXIF transpose, resizing, deletion
templates/              # Jinja2 templates and reusable partials
static/style.css        # Themeable responsive styles + Pygments code highlighting
schema.sql              # Idempotent PostgreSQL schema and migrations
tests/                  # pytest unit and integration tests
```

## Local Setup

1. **Create and activate a virtual environment** (Windows PowerShell):
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```

2. **Install dependencies**:
   ```powershell
   pip install -r requirements-dev.txt
   ```
   *(Use `requirements.txt` for production without `pytest`.)*

3. **Configure environment variables**:
   ```powershell
   Copy-Item .env.example .env
   python -c "import secrets; print(secrets.token_hex(32))"
   ```
   Set `SECRET_KEY` and `DATABASE_URL` in `.env`.

4. **Initialize or update the PostgreSQL database**:
   ```powershell
   psql $env:DATABASE_URL -f schema.sql
   ```
   `schema.sql` uses `IF NOT EXISTS` and includes idempotent `ALTER TABLE` migrations for newer columns (`users.bio`, `posts.is_draft`), so it is safe to re-run against an existing database.

5. **Run the development server**:
   ```powershell
   python app.py
   ```
   Open `http://127.0.0.1:5000`.

## Running Tests

Unit tests and CSRF checks run without PostgreSQL:

```powershell
pytest
```

To run the full PostgreSQL integration suite as well, point `TEST_DATABASE_URL` at a **dedicated test database** (tables are truncated between tests):

```powershell
$env:TEST_DATABASE_URL="postgresql://username:password@localhost:5432/flask_blog_test"
pytest
```

## Production Deployment

1. **Environment variables**:
   - `FLASK_ENV=production` — disables Flask debug mode and defaults `SESSION_COOKIE_SECURE=true`.
   - `SECRET_KEY` — strong random value kept secret.
   - `DATABASE_URL` — production PostgreSQL connection URI.
   - `TRUST_PROXY=true` — enable when running behind a TLS-terminating reverse proxy (Nginx, Render, Railway, etc.) so `ProxyFix` honors forwarded HTTPS headers.
   - `DB_POOL_MIN` / `DB_POOL_MAX` — tune pool size per Gunicorn worker (defaults `1` and `10`). Each worker shares one pool across its threads, so ensure `workers × DB_POOL_MAX` stays below PostgreSQL's `max_connections`.

2. **Run with Gunicorn** (Linux/macOS/containers):
   ```bash
   gunicorn --bind 0.0.0.0:8000 --workers 2 --threads 4 --timeout 60 app:app
   ```
   A lightweight liveness check is available at `GET /health` (returns `{"status": "ok"}`).

3. **Persistent uploads**:
   User-uploaded avatars and cover images are stored in `static/uploads/`. On ephemeral container hosts, mount a persistent volume at `static/uploads/` or back it with object storage (e.g., S3).
