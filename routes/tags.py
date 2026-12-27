from flask import Blueprint, jsonify, request, current_app
from db.connection import db_cursor

tags_bp = Blueprint('tags', __name__)

@tags_bp.route('/tags', methods=['GET'])
def get_tags():
    """Get all tags with post counts, optionally filtered by ?q= for autocomplete."""
    query = request.args.get('q', '').strip().lower()
    try:
        with db_cursor() as cur:
            if query:
                cur.execute('''
                    SELECT
                        tags.id,
                        tags.name,
                        COUNT(posts.id) AS post_count
                    FROM tags
                    JOIN post_tags ON tags.id = post_tags.tag_id
                    JOIN posts ON post_tags.post_id = posts.id AND posts.is_draft = FALSE
                    WHERE tags.name ILIKE %s
                    GROUP BY tags.id, tags.name
                    ORDER BY (tags.name ILIKE %s) DESC, post_count DESC, tags.name ASC
                    LIMIT 20
                ''', (f'%{query}%', f'{query}%'))
            else:
                cur.execute('''
                    SELECT
                        tags.id,
                        tags.name,
                        COUNT(posts.id) AS post_count
                    FROM tags
                    JOIN post_tags ON tags.id = post_tags.tag_id
                    JOIN posts ON post_tags.post_id = posts.id AND posts.is_draft = FALSE
                    GROUP BY tags.id, tags.name
                    ORDER BY post_count DESC, tags.name ASC
                ''')
            tags = cur.fetchall()

        return jsonify({'tags': tags, 'count': len(tags)}), 200

    except Exception:
        current_app.logger.exception('Error fetching tags')
        return jsonify({'error': 'An unexpected error occurred'}), 500

@tags_bp.route('/tags/<int:tag_id>/posts', methods=['GET'])
def get_posts_by_tag(tag_id):
    """Get all posts associated with a specific tag"""
    try:
        with db_cursor() as cur:
            cur.execute('SELECT id, name FROM tags WHERE id = %s', (tag_id,))
            tag = cur.fetchone()

            if not tag:
                return jsonify({'error': 'Tag not found'}), 404

            cur.execute('''
                SELECT
                    posts.id,
                    posts.user_id,
                    users.username,
                    posts.title,
                    posts.content,
                    posts.created_at,
                    posts.updated_at
                FROM posts
                JOIN post_tags ON posts.id = post_tags.post_id
                JOIN users ON posts.user_id = users.id
                WHERE post_tags.tag_id = %s AND posts.is_draft = FALSE
                ORDER BY posts.created_at DESC
            ''', (tag_id,))
            posts = cur.fetchall()

        return jsonify({'tag': tag, 'posts': posts, 'count': len(posts)}), 200

    except Exception:
        current_app.logger.exception('Error fetching posts by tag')
        return jsonify({'error': 'An unexpected error occurred'}), 500
