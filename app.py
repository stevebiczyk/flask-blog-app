from flask import Flask, jsonify, render_template, session, redirect, request
from flask_wtf.csrf import CSRFProtect, CSRFError
from werkzeug.middleware.proxy_fix import ProxyFix
from db.connection import db_cursor, close_db_pool
from routes.users import users_bp
from routes.posts import posts_bp
from routes.comments import comments_bp
from routes.tags import tags_bp
from routes.likes import likes_bp
import atexit
from datetime import datetime, timezone
import logging
import math
import os
import psycopg2
from psycopg2.pool import PoolError
from dotenv import load_dotenv
import markdown as md
from markupsafe import Markup
import nh3

from utils.image_handler import init_upload_folders

load_dotenv()

logging.basicConfig(level=logging.INFO)

app = Flask(__name__)

secret_key = os.getenv('SECRET_KEY')
if not secret_key:
    raise RuntimeError(
        'SECRET_KEY environment variable is not set. Copy .env.example to .env and configure it.'
    )

IS_PRODUCTION = os.getenv('FLASK_ENV', '').lower() == 'production'
SESSION_COOKIE_SECURE = os.getenv(
    'SESSION_COOKIE_SECURE',
    'true' if IS_PRODUCTION else 'false',
).lower() in ('true', '1', 'yes')

app.config['SECRET_KEY'] = secret_key
app.config['MAX_CONTENT_LENGTH'] = 6 * 1024 * 1024  # 6 MB cap for 5 MB uploads + form fields
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = SESSION_COOKIE_SECURE
app.config['PREFERRED_URL_SCHEME'] = 'https' if SESSION_COOKIE_SECURE else 'http'

if os.getenv('TRUST_PROXY', '').lower() in ('true', '1', 'yes'):
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

atexit.register(close_db_pool)

csrf = CSRFProtect(app)

@app.context_processor
def inject_current_user():
    """Expose logged-in user info and current year to all templates."""
    context = {'current_year': datetime.now(timezone.utc).year}
    if 'user_id' in session and 'username' in session:
        context['current_user'] = {
            'id': session['user_id'],
            'username': session['username'],
        }
    else:
        context['current_user'] = None
    return context

# Register blueprints
app.register_blueprint(users_bp, url_prefix='/api')
app.register_blueprint(posts_bp, url_prefix='/api')
app.register_blueprint(comments_bp, url_prefix='/api')
app.register_blueprint(tags_bp, url_prefix='/api')
app.register_blueprint(likes_bp, url_prefix='/api')

ALLOWED_MARKDOWN_TAGS = {
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'p', 'br', 'hr', 'blockquote', 'pre', 'code',
    'div', 'span', 'em', 'strong', 'del', 's', 'sub', 'sup',
    'ul', 'ol', 'li',
    'a', 'img',
    'table', 'thead', 'tbody', 'tr', 'th', 'td',
}

ALLOWED_MARKDOWN_ATTRIBUTES = {
    'a': {'href', 'title'},
    'img': {'src', 'alt', 'title'},
    'code': {'class'},
    'pre': {'class'},
    'div': {'class'},
    'span': {'class'},
}

@app.template_filter('markdown')
def markdown_filter(text):
    """Convert markdown text to sanitized HTML"""
    if not text:
        return Markup('')
    raw_html = md.markdown(text, extensions=['fenced_code', 'codehilite'])
    clean_html = nh3.clean(
        raw_html,
        tags=ALLOWED_MARKDOWN_TAGS,
        attributes=ALLOWED_MARKDOWN_ATTRIBUTES,
        url_schemes={'http', 'https', 'mailto'},
        link_rel='noopener noreferrer',
    )
    return Markup(clean_html)

@app.template_filter('reading_time')
def reading_time_filter(text):
    """Estimate reading time in minutes (~200 words per minute)."""
    if not text:
        return '1 min read'
    words = len(text.split())
    minutes = max(1, math.ceil(words / 200))
    return f'{minutes} min read'

@app.errorhandler(CSRFError)
def handle_csrf_error(e):
    if request.path.startswith('/api/'):
        return jsonify({'error': 'CSRF token missing or invalid'}), 400
    return render_template(
        'error.html',
        code=400,
        title='Invalid Request',
        message='Your form session expired or could not be verified. Please refresh and try again.',
    ), 400

@app.errorhandler(413)
def handle_file_too_large(e):
    if request.path.startswith('/api/'):
        return jsonify({'error': 'Uploaded file is too large. Maximum size is 5MB.'}), 413
    return render_template(
        'error.html',
        code=413,
        title='File Too Large',
        message='The uploaded file exceeds the 5MB limit.',
    ), 413

@app.errorhandler(404)
def handle_not_found(e):
    if request.path.startswith('/api/'):
        return jsonify({'error': 'Resource not found'}), 404
    return render_template(
        'error.html',
        code=404,
        title='Page Not Found',
        message='The page you are looking for does not exist.',
    ), 404

@app.errorhandler(500)
def handle_server_error(e):
    app.logger.exception('Unhandled server error')
    if request.path.startswith('/api/'):
        return jsonify({'error': 'An unexpected server error occurred'}), 500
    return render_template(
        'error.html',
        code=500,
        title='Server Error',
        message='Something went wrong on our end. Please try again later.',
    ), 500

POSTS_PER_PAGE = 10
SORT_OPTIONS = {
    'newest': 'posts.created_at DESC',
    'popular': 'like_count DESC, posts.created_at DESC',
    'discussed': 'comment_count DESC, posts.created_at DESC',
}

def get_pagination_and_sort():
    """Parse and validate ?page= and ?sort= query parameters."""
    raw_page = request.args.get('page', '1')
    try:
        page = max(1, int(raw_page))
    except ValueError:
        page = 1
    sort = request.args.get('sort', 'newest').strip().lower()
    if sort not in SORT_OPTIONS:
        sort = 'newest'
    return page, sort, SORT_OPTIONS[sort]

def build_pagination(total_count, page, per_page=POSTS_PER_PAGE):
    """Build pagination metadata and clamp page to valid bounds."""
    total_pages = max(1, math.ceil(total_count / per_page))
    page = min(page, total_pages)
    return {
        'page': page,
        'per_page': per_page,
        'total_count': total_count,
        'total_pages': total_pages,
        'has_prev': page > 1,
        'has_next': page < total_pages,
        'offset': (page - 1) * per_page,
        'limit': per_page,
    }

def attach_tags_to_posts(cur, posts):
    """Fetch and attach tags for a list of posts in a single batched query."""
    if not posts:
        return
    post_ids = [post['id'] for post in posts]
    cur.execute('''
        SELECT post_tags.post_id, tags.id, tags.name
        FROM post_tags
        JOIN tags ON post_tags.tag_id = tags.id
        WHERE post_tags.post_id = ANY(%s)
        ORDER BY tags.name ASC
    ''', (post_ids,))
    tags_by_post = {post_id: [] for post_id in post_ids}
    for row in cur.fetchall():
        tags_by_post[row['post_id']].append({'id': row['id'], 'name': row['name']})
    for post in posts:
        post['tags'] = tags_by_post[post['id']]

@app.route('/')
def home():
    page, sort, order_by = get_pagination_and_sort()
    try:
        with db_cursor() as cur:
            cur.execute('SELECT COUNT(*) AS count FROM posts WHERE is_draft = FALSE')
            total_count = cur.fetchone()['count']
            pagination = build_pagination(total_count, page)

            cur.execute(f'''
                SELECT 
                    posts.id,
                    posts.title,
                    posts.content,
                    posts.cover_image,
                    posts.created_at,
                    posts.updated_at,
                    users.username,
                    users.id as user_id,
                    users.profile_image,
                    COUNT(DISTINCT likes.user_id) as like_count,
                    COUNT(DISTINCT comments.id) as comment_count
                FROM posts
                JOIN users ON posts.user_id = users.id
                LEFT JOIN likes ON posts.id = likes.post_id
                LEFT JOIN comments ON posts.id = comments.post_id
                WHERE posts.is_draft = FALSE
                GROUP BY posts.id, posts.title, posts.content, posts.cover_image, posts.created_at, posts.updated_at, users.username, users.id, users.profile_image
                ORDER BY {order_by}
                LIMIT %s OFFSET %s
            ''', (pagination['limit'], pagination['offset']))
            posts = cur.fetchall()

            user_liked_posts = set()
            if 'user_id' in session:
                cur.execute(
                    'SELECT post_id FROM likes WHERE user_id = %s',
                    (session['user_id'],)
                )
                user_liked_posts = {row['post_id'] for row in cur.fetchall()}

            for post in posts:
                post['liked_by_user'] = post['id'] in user_liked_posts

            attach_tags_to_posts(cur, posts)

        return render_template('index.html', posts=posts, pagination=pagination, sort=sort)

    except (psycopg2.OperationalError, psycopg2.InterfaceError, PoolError):
        app.logger.exception('Database unavailable while loading home page')
        return render_template(
            'error.html',
            code=503,
            title='Service Unavailable',
            message='The database is temporarily unavailable. Please try again shortly.',
        ), 503

    except Exception:
        app.logger.exception('Error loading home page')
        return render_template(
            'error.html',
            code=500,
            title='Server Error',
            message='Unable to load posts right now.',
        ), 500

@app.route('/post/<int:post_id>')
def post_detail(post_id):
    """Display a single post with full Markdown, likes, tags, and comments."""
    try:
        with db_cursor() as cur:
            cur.execute('''
                SELECT
                    posts.id,
                    posts.title,
                    posts.content,
                    posts.cover_image,
                    posts.is_draft,
                    posts.created_at,
                    posts.updated_at,
                    users.username,
                    users.id as user_id,
                    users.profile_image,
                    COUNT(DISTINCT likes.user_id) as like_count
                FROM posts
                JOIN users ON posts.user_id = users.id
                LEFT JOIN likes ON posts.id = likes.post_id
                WHERE posts.id = %s
                GROUP BY posts.id, posts.title, posts.content, posts.cover_image, posts.is_draft, posts.created_at, posts.updated_at, users.username, users.id, users.profile_image
            ''', (post_id,))

            post = cur.fetchone()
            if not post:
                return render_template('error.html', code=404, title='Post Not Found', message='The requested post does not exist.'), 404

            # Hide drafts from everyone except their author
            if post['is_draft'] and session.get('user_id') != post['user_id']:
                return render_template('error.html', code=404, title='Post Not Found', message='The requested post does not exist.'), 404

            post['liked_by_user'] = False
            if 'user_id' in session:
                cur.execute(
                    'SELECT 1 FROM likes WHERE user_id = %s AND post_id = %s',
                    (session['user_id'], post_id)
                )
                post['liked_by_user'] = cur.fetchone() is not None

            cur.execute('''
                SELECT
                    comments.id,
                    comments.user_id,
                    comments.content,
                    comments.created_at,
                    users.username,
                    users.profile_image
                FROM comments
                JOIN users ON comments.user_id = users.id
                WHERE comments.post_id = %s
                ORDER BY comments.created_at ASC
            ''', (post_id,))
            post['comments'] = cur.fetchall()

            cur.execute('''
                SELECT tags.id, tags.name
                FROM tags
                JOIN post_tags ON tags.id = post_tags.tag_id
                WHERE post_tags.post_id = %s
                ORDER BY tags.name ASC
            ''', (post_id,))
            post['tags'] = cur.fetchall()

        return render_template('post_detail.html', post=post)

    except Exception:
        app.logger.exception('Error loading post %s', post_id)
        return render_template('error.html', code=500, title='Server Error', message='Unable to load post right now.'), 500

@app.route('/tags')
def all_tags_page():
    try:
        with db_cursor() as cur:
            cur.execute('''
                SELECT 
                    tags.id,
                    tags.name,
                    COUNT(posts.id) as post_count
                FROM tags
                JOIN post_tags ON tags.id = post_tags.tag_id
                JOIN posts ON post_tags.post_id = posts.id AND posts.is_draft = FALSE
                GROUP BY tags.id, tags.name
                ORDER BY post_count DESC, tags.name ASC
            ''')
            tags = cur.fetchall()

        return render_template('all_tags.html', tags=tags)

    except Exception:
        app.logger.exception('Error loading tags page')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load tags right now.'), 500

@app.route('/tags/<int:tag_id>')
def tag_page(tag_id):
    page, sort, order_by = get_pagination_and_sort()
    try:
        with db_cursor() as cur:
            cur.execute('SELECT id, name FROM tags WHERE id = %s', (tag_id,))
            tag = cur.fetchone()

            if not tag:
                return render_template('error.html', code=404, title='Tag Not Found', message='The requested tag does not exist.'), 404

            cur.execute('''
                SELECT COUNT(*) AS count
                FROM post_tags
                JOIN posts ON post_tags.post_id = posts.id
                WHERE post_tags.tag_id = %s AND posts.is_draft = FALSE
            ''', (tag_id,))
            total_count = cur.fetchone()['count']
            pagination = build_pagination(total_count, page)

            cur.execute(f'''
                SELECT
                    posts.id,
                    posts.title,
                    posts.content,
                    posts.created_at,
                    users.username,
                    users.id as user_id,
                    COUNT(DISTINCT likes.user_id) as like_count,
                    COUNT(DISTINCT comments.id) as comment_count
                FROM posts
                JOIN post_tags ON posts.id = post_tags.post_id
                JOIN users ON posts.user_id = users.id
                LEFT JOIN likes ON posts.id = likes.post_id
                LEFT JOIN comments ON posts.id = comments.post_id
                WHERE post_tags.tag_id = %s AND posts.is_draft = FALSE
                GROUP BY posts.id, posts.title, posts.content, posts.created_at, users.username, users.id
                ORDER BY {order_by}
                LIMIT %s OFFSET %s
            ''', (tag_id, pagination['limit'], pagination['offset']))
            posts = cur.fetchall()

            attach_tags_to_posts(cur, posts)

        return render_template('tag_page.html', tag=tag, posts=posts, pagination=pagination, sort=sort)

    except Exception:
        app.logger.exception('Error loading tag page')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load posts for this tag right now.'), 500

@app.route('/liked-posts')
def liked_posts_page():
    if 'user_id' not in session:
        return redirect('/login')

    try:
        with db_cursor() as cur:
            cur.execute('''
                SELECT
                    posts.id,
                    posts.title,
                    posts.content,
                    posts.created_at,
                    users.username,
                    users.id as user_id,
                    COUNT(DISTINCT comments.id) as comment_count,
                    COUNT(DISTINCT post_likes.user_id) as like_count
                FROM likes
                JOIN posts ON likes.post_id = posts.id
                JOIN users ON posts.user_id = users.id
                LEFT JOIN comments ON posts.id = comments.post_id
                LEFT JOIN likes as post_likes ON posts.id = post_likes.post_id
                WHERE likes.user_id = %s AND (posts.is_draft = FALSE OR posts.user_id = %s)
                GROUP BY posts.id, posts.title, posts.content, posts.created_at, users.username, users.id
                ORDER BY posts.created_at DESC
            ''', (session['user_id'], session['user_id']))
            posts = cur.fetchall()

            attach_tags_to_posts(cur, posts)

        return render_template('liked_posts.html', posts=posts)

    except Exception:
        app.logger.exception('Error loading liked posts')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load liked posts right now.'), 500

@app.route('/register')
def register_page():
    return render_template('register.html')

@app.route('/login')
def login_page():
    return render_template('login.html')

@app.route('/create-post')
def create_post_page():
    if 'user_id' not in session:
        return redirect('/login')
    return render_template('create_post.html')

@app.route('/drafts')
def drafts_page():
    """Display the logged-in user's unpublished drafts."""
    if 'user_id' not in session:
        return redirect('/login')

    try:
        with db_cursor() as cur:
            cur.execute('''
                SELECT
                    posts.id,
                    posts.title,
                    posts.content,
                    posts.cover_image,
                    posts.created_at,
                    posts.updated_at
                FROM posts
                WHERE posts.user_id = %s AND posts.is_draft = TRUE
                ORDER BY posts.updated_at DESC
            ''', (session['user_id'],))
            posts = cur.fetchall()
            attach_tags_to_posts(cur, posts)

        return render_template('drafts.html', posts=posts)

    except Exception:
        app.logger.exception('Error loading drafts page')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load drafts right now.'), 500

@app.route('/edit-post/<int:post_id>')
def edit_post_page(post_id):
    if 'user_id' not in session:
        return redirect('/login')

    try:
        with db_cursor() as cur:
            cur.execute('''
                SELECT id, user_id, title, content, cover_image, is_draft
                FROM posts
                WHERE id = %s
            ''', (post_id,))
            post = cur.fetchone()

            if not post:
                return render_template('error.html', code=404, title='Post Not Found', message='The requested post does not exist.'), 404

            if post['user_id'] != session['user_id']:
                return render_template('error.html', code=403, title='Forbidden', message='You can only edit your own posts.'), 403

            cur.execute('''
                SELECT tags.name
                FROM tags
                JOIN post_tags ON tags.id = post_tags.tag_id
                WHERE post_tags.post_id = %s
                ORDER BY tags.name ASC
            ''', (post_id,))
            post['tags'] = ', '.join(row['name'] for row in cur.fetchall())

        return render_template('edit_post.html', post=post)

    except Exception:
        app.logger.exception('Error loading post for editing')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load post right now.'), 500

@app.route('/user/<username>')
def user_profile(username):
    """Display user profile page"""
    page, sort, order_by = get_pagination_and_sort()
    try:
        with db_cursor() as cur:
            cur.execute('''
                SELECT id, username, email, profile_image, bio, created_at 
                FROM users 
                WHERE username = %s
            ''', (username,))
            user = cur.fetchone()

            if not user:
                return render_template('error.html', code=404, title='User Not Found', message='The requested user profile does not exist.'), 404

            cur.execute('SELECT COUNT(*) AS count FROM posts WHERE user_id = %s AND is_draft = FALSE', (user['id'],))
            total_count = cur.fetchone()['count']
            pagination = build_pagination(total_count, page)

            cur.execute(f'''
                SELECT 
                    posts.id,
                    posts.title,
                    posts.content,
                    posts.cover_image,
                    posts.created_at,
                    posts.updated_at,
                    COUNT(DISTINCT likes.user_id) as like_count,
                    COUNT(DISTINCT comments.id) as comment_count
                FROM posts
                LEFT JOIN likes ON posts.id = likes.post_id
                LEFT JOIN comments ON posts.id = comments.post_id
                WHERE posts.user_id = %s AND posts.is_draft = FALSE
                GROUP BY posts.id, posts.title, posts.content, posts.cover_image, posts.created_at, posts.updated_at
                ORDER BY {order_by}
                LIMIT %s OFFSET %s
            ''', (user['id'], pagination['limit'], pagination['offset']))
            posts = cur.fetchall()

        return render_template('user_profile.html', user=user, posts=posts, pagination=pagination, sort=sort)

    except Exception:
        app.logger.exception('Error loading user profile')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load user profile right now.'), 500

@app.route('/search')
def search_page():
    page, sort, order_by = get_pagination_and_sort()
    query = request.args.get('q', '').strip()
    if not query:
        return render_template('search.html', posts=[], query='', pagination=None, sort=sort)

    try:
        search_query = f"%{query}%"
        where_clause = '''
            posts.is_draft = FALSE
            AND (
                posts.title ILIKE %s
                OR posts.content ILIKE %s
                OR users.username ILIKE %s
                OR EXISTS (
                    SELECT 1
                    FROM post_tags
                    JOIN tags ON post_tags.tag_id = tags.id
                    WHERE post_tags.post_id = posts.id
                      AND tags.name ILIKE %s
                )
            )
        '''
        search_params = (search_query, search_query, search_query, search_query)

        with db_cursor() as cur:
            cur.execute(f'''
                SELECT COUNT(*) AS count
                FROM posts
                JOIN users ON posts.user_id = users.id
                WHERE {where_clause}
            ''', search_params)
            total_count = cur.fetchone()['count']
            pagination = build_pagination(total_count, page)

            cur.execute(f'''
                SELECT 
                    posts.id,
                    posts.title,
                    posts.content,
                    posts.created_at,
                    users.username,
                    users.id as user_id,
                    COUNT(DISTINCT likes.user_id) as like_count,
                    COUNT(DISTINCT comments.id) as comment_count
                FROM posts
                JOIN users ON posts.user_id = users.id
                LEFT JOIN likes ON posts.id = likes.post_id
                LEFT JOIN comments ON posts.id = comments.post_id
                WHERE {where_clause}
                GROUP BY posts.id, posts.title, posts.content, posts.created_at, users.username, users.id
                ORDER BY {order_by}
                LIMIT %s OFFSET %s
            ''', (*search_params, pagination['limit'], pagination['offset']))
            posts = cur.fetchall()

            attach_tags_to_posts(cur, posts)

        return render_template('search.html', posts=posts, query=query, pagination=pagination, sort=sort)

    except (psycopg2.OperationalError, psycopg2.InterfaceError, PoolError):
        app.logger.exception('Database unavailable while searching posts')
        return render_template(
            'error.html',
            code=503,
            title='Service Unavailable',
            message='The database is temporarily unavailable. Please try again shortly.',
        ), 503

    except Exception:
        app.logger.exception('Error searching posts')
        return render_template(
            'error.html',
            code=500,
            title='Server Error',
            message='Unable to search posts right now.',
        ), 500

@app.route('/settings')
def settings_page():
    if 'user_id' not in session:
        return redirect('/login')

    try:
        with db_cursor() as cur:
            cur.execute('''
                SELECT id, username, email, profile_image, bio 
                FROM users 
                WHERE id = %s
            ''', (session['user_id'],))
            user = cur.fetchone()

        if not user:
            return render_template('error.html', code=404, title='User Not Found', message='Your account could not be found.'), 404

        return render_template('settings.html', user=user)

    except Exception:
        app.logger.exception('Error loading settings page')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load settings right now.'), 500

@app.route('/health')
def health_check():
    """Lightweight liveness check endpoint for load balancers and containers."""
    return jsonify({'status': 'ok'}), 200

with app.app_context():
    init_upload_folders()
    
if __name__ == '__main__':
    app.run(debug=not IS_PRODUCTION)
