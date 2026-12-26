from flask import Flask, jsonify, render_template, session, redirect, request
from flask_wtf.csrf import CSRFProtect, CSRFError
from db.connection import get_db_connection
from routes.users import users_bp
from routes.posts import posts_bp
from routes.comments import comments_bp
from routes.tags import tags_bp
from routes.likes import likes_bp
import logging
import os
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

app.config['SECRET_KEY'] = secret_key
app.config['MAX_CONTENT_LENGTH'] = 6 * 1024 * 1024  # 6 MB cap for 5 MB uploads + form fields
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

csrf = CSRFProtect(app)

@app.context_processor
def inject_current_user():
    """Expose logged-in user info from the session to all templates."""
    if 'user_id' in session and 'username' in session:
        return {
            'current_user': {
                'id': session['user_id'],
                'username': session['username'],
            }
        }
    return {'current_user': None}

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

@app.route('/')
def home():
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Get all posts with user information, like counts, and comment counts
        cur.execute('''
            SELECT 
                posts.id,
                posts.title,
                posts.content,
                posts.cover_image,
                posts.created_at,
                users.username,
                users.id as user_id,
                users.profile_image,
                COUNT(DISTINCT likes.user_id) as like_count,
                COUNT(DISTINCT comments.id) as comment_count
            FROM posts
            JOIN users ON posts.user_id = users.id
            LEFT JOIN likes ON posts.id = likes.post_id
            LEFT JOIN comments ON posts.id = comments.post_id
            GROUP BY posts.id, posts.title, posts.content, posts.cover_image, posts.created_at, users.username, users.id, users.profile_image
            ORDER BY posts.created_at DESC
        ''')
        
        posts = cur.fetchall()
        
        # Get current user's liked posts if logged in
        user_liked_posts = set()
        if 'user_id' in session:
            cur.execute(
                'SELECT post_id FROM likes WHERE user_id = %s',
                (session['user_id'],)
            )
            user_liked_posts = {row['post_id'] for row in cur.fetchall()}
        
        # Attach like status and tags for each post
        for post in posts:
            post['liked_by_user'] = post['id'] in user_liked_posts
            cur.execute('''
                SELECT tags.id,
                       tags.name
                FROM tags
                JOIN post_tags ON tags.id = post_tags.tag_id
                WHERE post_tags.post_id = %s
                ORDER BY tags.name ASC
            ''', (post['id'],))
            post['tags'] = cur.fetchall()

        cur.close()
        conn.close()
        
        return render_template('index.html', posts=posts)
        
    except Exception:
        app.logger.exception('Error loading home page')
        return render_template('index.html', posts=[], error='Unable to load posts right now.')
    
@app.route('/post/<int:post_id>')
def post_detail(post_id):
    """Display a single post with full Markdown, likes, tags, and comments."""
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        cur.execute('''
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
                COUNT(DISTINCT likes.user_id) as like_count
            FROM posts
            JOIN users ON posts.user_id = users.id
            LEFT JOIN likes ON posts.id = likes.post_id
            WHERE posts.id = %s
            GROUP BY posts.id, posts.title, posts.content, posts.cover_image, posts.created_at, posts.updated_at, users.username, users.id, users.profile_image
        ''', (post_id,))

        post = cur.fetchone()
        if not post:
            cur.close()
            conn.close()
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

        cur.close()
        conn.close()

        return render_template('post_detail.html', post=post)

    except Exception:
        app.logger.exception('Error loading post %s', post_id)
        return render_template('error.html', code=500, title='Server Error', message='Unable to load post right now.'), 500

@app.route('/tags')
def all_tags_page():
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Get all tags with post counts
        cur.execute('''
            SELECT 
                tags.id,
                tags.name,
                COUNT(post_tags.post_id) as post_count
            FROM tags
            LEFT JOIN post_tags ON tags.id = post_tags.tag_id
            GROUP BY tags.id, tags.name
            HAVING COUNT(post_tags.post_id) > 0
            ORDER BY post_count DESC, tags.name ASC
        ''')
        
        tags = cur.fetchall()
        cur.close()
        conn.close()
        
        return render_template('all_tags.html', tags=tags)
        
    except Exception:
        app.logger.exception('Error loading tags page')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load tags right now.'), 500

@app.route('/tags/<int:tag_id>')
def tag_page(tag_id):
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # Get tag details
        cur.execute('SELECT id, name FROM tags WHERE id = %s', (tag_id,))
        tag = cur.fetchone()

        if not tag:
            cur.close()
            conn.close()
            return render_template('error.html', code=404, title='Tag Not Found', message='The requested tag does not exist.'), 404

        # Get posts with this tag
        cur.execute('''
            SELECT
                posts.id,
                posts.title,
                posts.content,
                posts.created_at,
                users.username,
                users.id as user_id,
                COUNT(DISTINCT comments.id) as comment_count
            FROM posts
            JOIN post_tags ON posts.id = post_tags.post_id
            JOIN users ON posts.user_id = users.id
            LEFT JOIN comments ON posts.id = comments.post_id
            WHERE post_tags.tag_id = %s
            GROUP BY posts.id, posts.title, posts.content, posts.created_at, users.username, users.id
            ORDER BY posts.created_at DESC
        ''', (tag_id,))

        posts = cur.fetchall()

        # Get tags for each post
        for post in posts:
            cur.execute('''
                SELECT tags.id, tags.name
                FROM tags
                JOIN post_tags ON tags.id = post_tags.tag_id
                WHERE post_tags.post_id = %s
                ORDER BY tags.name ASC
            ''', (post['id'],))
            post['tags'] = cur.fetchall()

        cur.close()
        conn.close()

        return render_template('tag_page.html', tag=tag, posts=posts)

    except Exception:
        app.logger.exception('Error loading tag page')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load posts for this tag right now.'), 500
    
@app.route('/liked-posts')
def liked_posts_page():
    # Check if user is logged in 
    if 'user_id' not in session:
        return redirect('/login')
    
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        user_id = session['user_id']
        
        # Get all posts liked by the user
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
            WHERE likes.user_id = %s
            GROUP BY posts.id, posts.title, posts.content, posts.created_at, users.username, users.id
            ORDER BY posts.created_at DESC
        ''', (user_id,))
        
        posts = cur.fetchall()
        
        # Get tags for each post
        for post in posts:
            cur.execute('''
                SELECT tags.id,
                       tags.name
                FROM tags
                JOIN post_tags ON tags.id = post_tags.tag_id
                WHERE post_tags.post_id = %s
                ORDER BY tags.name ASC
            ''', (post['id'],))
            
            post['tags'] = cur.fetchall()

        cur.close()
        conn.close()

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
    # Check if user is logged in 
    if 'user_id' not in session:
        return redirect('/login')
    return render_template('create_post.html')

@app.route('/edit-post/<int:post_id>')
def edit_post_page(post_id):
    # Check if user is logged in 
    if 'user_id' not in session:
        return redirect('/login')
    
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Get post and verify ownership
        cur.execute('''
            SELECT id, user_id, title, content, cover_image
            FROM posts
            WHERE id = %s
        ''', (post_id,))

        post = cur.fetchone()

        if not post:
            cur.close()
            conn.close()
            return render_template('error.html', code=404, title='Post Not Found', message='The requested post does not exist.'), 404

        if post['user_id'] != session['user_id']:
            cur.close()
            conn.close()
            return render_template('error.html', code=403, title='Forbidden', message='You can only edit your own posts.'), 403

        # Load existing tags for the edit form
        cur.execute('''
            SELECT tags.name
            FROM tags
            JOIN post_tags ON tags.id = post_tags.tag_id
            WHERE post_tags.post_id = %s
            ORDER BY tags.name ASC
        ''', (post_id,))
        post['tags'] = ', '.join(row['name'] for row in cur.fetchall())

        cur.close()
        conn.close()

        return render_template('edit_post.html', post=post)
    
    except Exception:
        app.logger.exception('Error loading post for editing')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load post right now.'), 500
    
# User profile route    
@app.route('/user/<username>')
def user_profile(username):
    """Display user profile page"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Get user information
        cur.execute('''
            SELECT id, username, email, profile_image, created_at 
            FROM users 
            WHERE username = %s
        ''', (username,))
        
        user = cur.fetchone()
        
        if not user:
            cur.close()
            conn.close()
            return render_template('error.html', code=404, title='User Not Found', message='The requested user profile does not exist.'), 404
        
        # Get user's posts with comment counts
        cur.execute('''
            SELECT 
                posts.id,
                posts.title,
                posts.content,
                posts.cover_image,
                posts.created_at,
                posts.updated_at,
                COUNT(DISTINCT comments.id) as comment_count
            FROM posts
            LEFT JOIN comments ON posts.id = comments.post_id
            WHERE posts.user_id = %s
            GROUP BY posts.id, posts.title, posts.content, posts.cover_image, posts.created_at, posts.updated_at
            ORDER BY posts.created_at DESC
        ''', (user['id'],))
        
        posts = cur.fetchall()
        
        cur.close()
        conn.close()
        
        return render_template('user_profile.html', user=user, posts=posts)
    
    except Exception:
        app.logger.exception('Error loading user profile')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load user profile right now.'), 500
    
@app.route('/search')
def search_page():
    query = request.args.get('q', '').strip()
    if not query:
        return render_template('search.html', posts=[], query='')
    
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Search posts by title or content
        search_query = f"%{query}%"
        cur.execute('''
            SELECT 
                posts.id,
                posts.title,
                posts.content,
                posts.created_at,
                users.username,
                users.id as user_id,
                COUNT(comments.id) as comment_count
            FROM posts
            JOIN users ON posts.user_id = users.id
            LEFT JOIN comments ON posts.id = comments.post_id
            WHERE posts.title ILIKE %s OR posts.content ILIKE %s
            GROUP BY posts.id, posts.title, posts.content, posts.created_at, users.username, users.id
            ORDER BY posts.created_at DESC
        ''', (search_query, search_query))
        
        posts = cur.fetchall()
        
        cur.close()
        conn.close()
        
        return render_template('search.html', posts=posts, query=query)
    
    except Exception:
        app.logger.exception('Error searching posts')
        return render_template('search.html', posts=[], query=query, error='Unable to search posts right now.')
    
@app.route('/settings')
def settings_page():
    # Check if user is logged in 
    if 'user_id' not in session:
        return redirect('/login')
    
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Get user information
        cur.execute('''
            SELECT id, username, email, profile_image 
            FROM users 
            WHERE id = %s
        ''', (session['user_id'],))
        
        user = cur.fetchone()
        cur.close()
        conn.close()
        
        if not user:
            return render_template('error.html', code=404, title='User Not Found', message='Your account could not be found.'), 404
        
        return render_template('settings.html', user=user)
    
    except Exception:
        app.logger.exception('Error loading settings page')
        return render_template('error.html', code=500, title='Server Error', message='Unable to load settings right now.'), 500

with app.app_context():
    init_upload_folders()
    
if __name__ == '__main__':
    app.run(debug=True)
