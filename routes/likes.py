from flask import Blueprint, jsonify, session, current_app
from db.connection import db_cursor

likes_bp = Blueprint('likes', __name__)

@likes_bp.route('/posts/<int:post_id>/like', methods=['POST'])
def like_post(post_id):
    """Like or unlike a post."""
    if 'user_id' not in session:
        return jsonify({'error': 'You must be logged in to like posts'}), 401

    user_id = session['user_id']

    try:
        with db_cursor(commit=True) as cur:
            cur.execute('SELECT user_id, is_draft FROM posts WHERE id = %s', (post_id,))
            post = cur.fetchone()
            if not post or (post['is_draft'] and post['user_id'] != user_id):
                return jsonify({'error': 'Post not found'}), 404

            cur.execute('SELECT 1 FROM likes WHERE user_id = %s AND post_id = %s', (user_id, post_id))
            existing_like = cur.fetchone()

            if existing_like:
                cur.execute('DELETE FROM likes WHERE user_id = %s AND post_id = %s', (user_id, post_id))
                action = 'unliked'
            else:
                cur.execute('INSERT INTO likes (user_id, post_id) VALUES (%s, %s)', (user_id, post_id))
                action = 'liked'

            cur.execute('SELECT COUNT(*) FROM likes WHERE post_id = %s', (post_id,))
            like_count = cur.fetchone()['count']

        return jsonify({'message': f'Post {action} successfully', 'action': action, 'like_count': like_count, 'liked': action == 'liked'}), 200

    except Exception:
        current_app.logger.exception('Error toggling like')
        return jsonify({'error': 'An unexpected error occurred'}), 500

@likes_bp.route('/posts/<int:post_id>/likes', methods=['GET'])
def get_post_likes(post_id):
    """Get all users who liked a post."""
    try:
        with db_cursor() as cur:
            cur.execute('SELECT user_id, is_draft FROM posts WHERE id = %s', (post_id,))
            post = cur.fetchone()
            if not post or (post['is_draft'] and session.get('user_id') != post['user_id']):
                return jsonify({'error': 'Post not found'}), 404

            cur.execute('''
                SELECT users.id, users.username, likes.created_at
                FROM likes
                JOIN users ON likes.user_id = users.id
                WHERE likes.post_id = %s
                ORDER BY likes.created_at DESC
            ''', (post_id,))
            likes = cur.fetchall()

        return jsonify({'likes': likes, 'count': len(likes)}), 200

    except Exception:
        current_app.logger.exception('Error fetching post likes')
        return jsonify({'error': 'An unexpected error occurred'}), 500

@likes_bp.route('/users/<int:user_id>/liked-posts', methods=['GET'])
def get_user_liked_posts(user_id):
    """Get all posts a user has liked."""
    viewer_id = session.get('user_id')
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
                GROUP BY posts.id, posts.title, posts.content, posts.created_at, users.username, users.id, likes.created_at
                ORDER BY likes.created_at DESC, posts.id DESC
            ''', (user_id, viewer_id))
            posts = cur.fetchall()

        return jsonify({
            'posts': posts,
            'count': len(posts)
        }), 200

    except Exception:
        current_app.logger.exception('Error fetching liked posts')
        return jsonify({'error': 'An unexpected error occurred'}), 500
