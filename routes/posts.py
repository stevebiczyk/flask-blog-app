from flask import Blueprint, request, jsonify, session, current_app
from db.connection import db_cursor
from utils.image_handler import save_post_image, delete_image

posts_bp = Blueprint('posts', __name__)

MAX_TAG_LENGTH = 100


def normalize_tags(raw_tags):
    """Strip, lowercase, deduplicate, and validate tags against MAX_TAG_LENGTH.

    Returns (normalized_tags, error_message).
    """
    normalized = []
    seen = set()
    for tag in raw_tags:
        if not isinstance(tag, str):
            return None, 'Tags must be a list of strings'
        tag_name = tag.strip().lower()
        if not tag_name:
            continue
        if len(tag_name) > MAX_TAG_LENGTH:
            return None, f'Each tag must be {MAX_TAG_LENGTH} characters or fewer'
        if tag_name not in seen:
            seen.add(tag_name)
            normalized.append(tag_name)
    return normalized, None

@posts_bp.route('/posts', methods=['GET'])
def get_posts():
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
                    users.id as user_id
                FROM posts
                JOIN users ON posts.user_id = users.id
                WHERE posts.is_draft = FALSE
                ORDER BY posts.created_at DESC
            ''')
            posts = cur.fetchall()

        return jsonify({'posts': posts, 'count': len(posts)})
    
    except Exception:
        current_app.logger.exception('Error fetching posts')
        return jsonify({'error': 'An unexpected error occurred'}), 500


@posts_bp.route('/drafts', methods=['GET'])
def get_drafts():
    """Get all unpublished drafts belonging to the current user."""
    if 'user_id' not in session:
        return jsonify({'error': 'You must be logged in to view drafts'}), 401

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
                    users.id as user_id
                FROM posts
                JOIN users ON posts.user_id = users.id
                WHERE posts.user_id = %s AND posts.is_draft = TRUE
                ORDER BY posts.updated_at DESC
            ''', (session['user_id'],))
            posts = cur.fetchall()

        return jsonify({'posts': posts, 'count': len(posts)}), 200

    except Exception:
        current_app.logger.exception('Error fetching drafts')
        return jsonify({'error': 'An unexpected error occurred'}), 500
    
    
@posts_bp.route('/posts/<int:post_id>', methods=['GET'])
def get_post(post_id):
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
                    users.id as user_id
                FROM posts
                JOIN users ON posts.user_id = users.id
                WHERE posts.id = %s
            ''', (post_id,))
            post = cur.fetchone()

        if post is None or (post['is_draft'] and session.get('user_id') != post['user_id']):
            return jsonify({'error': 'Post not found'}), 404

        return jsonify({'post': post})
    
    except Exception:
        current_app.logger.exception('Error fetching post')
        return jsonify({'error': 'An unexpected error occurred'}), 500
    
@posts_bp.route('/posts/search', methods=['GET'])
def search_posts():
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify({'posts': [], 'count': 0, 'query': ''})
    
    try:
        search_query = f"%{query}%"
        with db_cursor() as cur:
            cur.execute('''
                SELECT 
                    posts.id,
                    posts.title,
                    posts.content,
                    posts.created_at,
                    posts.updated_at,
                    users.username,
                    users.id as user_id
                FROM posts
                JOIN users ON posts.user_id = users.id
                WHERE posts.is_draft = FALSE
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
                ORDER BY posts.created_at DESC
            ''', (search_query, search_query, search_query, search_query))
            posts = cur.fetchall()

        return jsonify({'posts': posts, 'count': len(posts), 'query': query})
    
    except Exception:
        current_app.logger.exception('Error searching posts')
        return jsonify({'error': 'An unexpected error occurred'}), 500
    
@posts_bp.route('/posts', methods=['POST'])
def create_post():
    # Check if user is authenticated
    if 'user_id' not in session:
        return jsonify({'error': 'You must be logged in to create a post'}), 401
    
    # Handle multipart form data (for file uploads) vs JSON
    is_draft = False
    if request.content_type and 'multipart/form-data' in request.content_type:
        title = request.form.get('title', '').strip()
        content = request.form.get('content', '').strip()
        tags_input = request.form.get('tags', '')
        cover_image_file = request.files.get('cover_image')
        is_draft = request.form.get('is_draft', '').lower() in ('true', '1', 'yes', 'on')
        
        # Parse tags from comma-separated string
        if tags_input:
            raw_tags = tags_input.split(',')
        else:
            raw_tags = []
    else:
        # Handle JSON data (for API calls without images)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({'error': 'No data provided'}), 400

        raw_title = data.get('title')
        raw_content = data.get('content', '')
        raw_tags = data.get('tags', [])
        raw_is_draft = data.get('is_draft', False)
        if not isinstance(raw_is_draft, bool):
            return jsonify({'error': 'is_draft must be a boolean'}), 400
        is_draft = raw_is_draft

        if not isinstance(raw_title, str) or not isinstance(raw_content, str):
            return jsonify({'error': 'Title and content must be strings'}), 400
        if not isinstance(raw_tags, list):
            return jsonify({'error': 'Tags must be a list of strings'}), 400

        title = raw_title.strip()
        content = raw_content.strip()
        cover_image_file = None

    tags, tag_error = normalize_tags(raw_tags)
    if tag_error:
        return jsonify({'error': tag_error}), 400

    # Validate input (works for both multipart and JSON)
    if not title:
        return jsonify({'error': 'Title is required'}), 400
    if len(title) > 200:
        return jsonify({'error': 'Title must be 200 characters or fewer'}), 400

    user_id = session['user_id']
    cover_image_path = None

    # Save cover image if provided
    if cover_image_file and cover_image_file.filename:
        cover_image_file.seek(0, 2)
        file_size = cover_image_file.tell()
        cover_image_file.seek(0)
        if file_size > 5 * 1024 * 1024:
            return jsonify({'error': 'Cover image too large. Maximum size is 5MB'}), 400

        cover_image_path = save_post_image(cover_image_file)
        if not cover_image_path:
            return jsonify({'error': 'Failed to save cover image'}), 400
    
    try:
        with db_cursor(commit=True) as cur:
            cur.execute(
                'INSERT INTO posts (user_id, title, content, cover_image, is_draft) VALUES (%s, %s, %s, %s, %s) RETURNING id, user_id, title, content, cover_image, is_draft, created_at, updated_at',
                (user_id, title, content, cover_image_path, is_draft)
            )
            post = cur.fetchone()
            post_id = post['id']

            if tags:
                for tag_name in tags:
                    cur.execute('SELECT id FROM tags WHERE name = %s', (tag_name,))
                    tag = cur.fetchone()

                    if tag:
                        tag_id = tag['id']
                    else:
                        cur.execute('INSERT INTO tags (name) VALUES (%s) RETURNING id', (tag_name,))
                        tag_id = cur.fetchone()['id']

                    cur.execute('INSERT INTO post_tags (post_id, tag_id) VALUES (%s, %s) ON CONFLICT DO NOTHING', (post_id, tag_id))

        return jsonify({
            'message': 'Draft saved successfully' if is_draft else 'Post created successfully',
            'post': {
                'id': post['id'],
                'user_id': post['user_id'],
                'title': post['title'],
                'content': post['content'],
                'cover_image': post['cover_image'],
                'is_draft': post['is_draft'],
                'created_at': str(post['created_at']),
                'updated_at': str(post['updated_at']),
                'tags': tags
            }
        }), 201
        
    except Exception:
        # Delete saved cover image if post creation fails
        if cover_image_path:
            delete_image(cover_image_path)
        current_app.logger.exception('Error creating post')
        return jsonify({'error': 'An unexpected error occurred'}), 500
    
@posts_bp.route('/posts/<int:post_id>', methods=['PUT'])
def update_post(post_id):
    # Check if user is authenticated
    if 'user_id' not in session:
        return jsonify({'error': 'You must be logged in to update a post'}), 401

    cover_image_file = None
    remove_cover_image = False
    is_draft = None

    if request.content_type and 'multipart/form-data' in request.content_type:
        raw_title = request.form.get('title')
        raw_content = request.form.get('content')
        if 'tags' in request.form:
            tags_input = request.form.get('tags', '')
            tags = [tag.strip() for tag in tags_input.split(',') if tag.strip()]
        else:
            tags = None
        if 'is_draft' in request.form:
            is_draft = request.form.get('is_draft', '').lower() in ('true', '1', 'yes', 'on')
        cover_image_file = request.files.get('cover_image')
        remove_cover_image = request.form.get('remove_cover_image', '').lower() in ('true', '1', 'yes', 'on')
    else:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({'error': 'Invalid request body'}), 400

        raw_title = data.get('title')
        raw_content = data.get('content')
        tags = data.get('tags')  # Only update tags if explicitly provided
        raw_remove_cover_image = data.get('remove_cover_image', False)
        if not isinstance(raw_remove_cover_image, bool):
            return jsonify({'error': 'remove_cover_image must be a boolean'}), 400
        remove_cover_image = raw_remove_cover_image
        if 'is_draft' in data:
            raw_is_draft = data['is_draft']
            if not isinstance(raw_is_draft, bool):
                return jsonify({'error': 'is_draft must be a boolean'}), 400
            is_draft = raw_is_draft

        if tags is not None and not isinstance(tags, list):
            return jsonify({'error': 'Tags must be a list of strings'}), 400

    if tags is not None:
        tags, tag_error = normalize_tags(tags)
        if tag_error:
            return jsonify({'error': tag_error}), 400

    # Allow quick draft publish/unpublish calls (only is_draft sent) without resending title/content
    is_draft_toggle_only = (
        is_draft is not None
        and raw_title is None
        and raw_content is None
        and tags is None
        and not (cover_image_file and cover_image_file.filename)
        and not remove_cover_image
    )

    if is_draft_toggle_only:
        title = None
        content = None
    else:
        if not isinstance(raw_title, str) or not raw_title.strip():
            return jsonify({'error': 'Title is required'}), 400
        title = raw_title.strip()
        if len(title) > 200:
            return jsonify({'error': 'Title must be 200 characters or fewer'}), 400

        if not isinstance(raw_content, str) or not raw_content.strip():
            return jsonify({'error': 'Content is required'}), 400
        content = raw_content.strip()

    saved_new_image = None
    cover_to_delete = None
    try:
        with db_cursor(commit=True) as cur:
            cur.execute('SELECT user_id, title, content, cover_image, is_draft FROM posts WHERE id = %s', (post_id,))
            post = cur.fetchone()

            user_id = session['user_id']

            if not post:
                return jsonify({'error': 'Post not found'}), 404

            if post['user_id'] != user_id:
                return jsonify({'error': 'You can only edit your own posts'}), 403

            final_title = title if title is not None else post['title']
            final_content = content if content is not None else post['content']
            final_is_draft = is_draft if is_draft is not None else post['is_draft']

            old_cover_image = post['cover_image']
            new_cover_image = old_cover_image

            if cover_image_file and cover_image_file.filename:
                cover_image_file.seek(0, 2)
                file_size = cover_image_file.tell()
                cover_image_file.seek(0)
                if file_size > 5 * 1024 * 1024:
                    return jsonify({'error': 'Cover image too large. Maximum size is 5MB'}), 400

                saved_new_image = save_post_image(cover_image_file)
                if not saved_new_image:
                    return jsonify({'error': 'Failed to save cover image'}), 400
                new_cover_image = saved_new_image
                cover_to_delete = old_cover_image
            elif remove_cover_image and old_cover_image:
                new_cover_image = None
                cover_to_delete = old_cover_image

            cur.execute(
                '''
                UPDATE posts
                SET title = %s, content = %s, cover_image = %s, is_draft = %s, updated_at = NOW()
                WHERE id = %s
                RETURNING id, user_id, title, content, cover_image, is_draft, created_at, updated_at
                ''',
                (final_title, final_content, new_cover_image, final_is_draft, post_id)
            )
            updated_post = cur.fetchone()

            if tags is not None:
                cur.execute('DELETE FROM post_tags WHERE post_id = %s', (post_id,))
                for tag_name in tags:
                    cur.execute('SELECT id FROM tags WHERE name = %s', (tag_name,))
                    tag = cur.fetchone()

                    if tag:
                        tag_id = tag['id']
                    else:
                        cur.execute('INSERT INTO tags (name) VALUES (%s) RETURNING id', (tag_name,))
                        tag_id = cur.fetchone()['id']

                    cur.execute(
                        'INSERT INTO post_tags (post_id, tag_id) VALUES (%s, %s) ON CONFLICT DO NOTHING',
                        (post_id, tag_id)
                    )
            else:
                cur.execute('''
                    SELECT tags.name
                    FROM tags
                    JOIN post_tags ON tags.id = post_tags.tag_id
                    WHERE post_tags.post_id = %s
                    ORDER BY tags.name ASC
                ''', (post_id,))
                tags = [row['name'] for row in cur.fetchall()]

        # Delete replaced/removed cover image only after DB commit succeeds
        if cover_to_delete:
            delete_image(cover_to_delete)

        return jsonify({
            'message': 'Post updated successfully',
            'post': {
                'id': updated_post['id'],
                'user_id': updated_post['user_id'],
                'title': updated_post['title'],
                'content': updated_post['content'],
                'cover_image': updated_post['cover_image'],
                'is_draft': updated_post['is_draft'],
                'created_at': str(updated_post['created_at']),
                'updated_at': str(updated_post['updated_at']),
                'tags': tags
            }
        }), 200

    except Exception:
        if saved_new_image:
            delete_image(saved_new_image)
        current_app.logger.exception('Error updating post')
        return jsonify({'error': 'An unexpected error occurred'}), 500
    
@posts_bp.route('/posts/<int:post_id>', methods=['DELETE'])
def delete_post(post_id):
    # Check if user is authenticated
    if 'user_id' not in session:
        return jsonify({'error': 'You must be logged in to delete a post'}), 401
    
    user_id = session['user_id']
    
    try:
        with db_cursor(commit=True) as cur:
            cur.execute('SELECT user_id, cover_image FROM posts WHERE id = %s', (post_id,))
            post = cur.fetchone()

            if not post:
                return jsonify({'error': 'Post not found'}), 404

            if post['user_id'] != user_id:
                return jsonify({'error': 'You can only delete your own posts'}), 403

            cur.execute('DELETE FROM posts WHERE id = %s', (post_id,))

        if post['cover_image']:
            delete_image(post['cover_image'])

        return jsonify({'message': 'Post deleted successfully'}), 200
        
    except Exception:
        current_app.logger.exception('Error deleting post')
        return jsonify({'error': 'An unexpected error occurred'}), 500