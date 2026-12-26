from flask import Blueprint, request, jsonify, session, current_app
from db.connection import get_db_connection

comments_bp = Blueprint('comments', __name__)

@comments_bp.route('/posts/<int:post_id>/comments', methods=['POST'])
def create_comment(post_id):
    # Check if user is logged in
    if 'user_id' not in session:
        return jsonify({'error': 'You must be logged in to comment'}), 401
    
    data = request.get_json(silent=True)
    
    # Validate input
    raw_content = data.get('content') if isinstance(data, dict) else None
    content = raw_content.strip() if isinstance(raw_content, str) else ''
    if not content:
        return jsonify({'error': 'Content is required'}), 400
    
    user_id = session['user_id']  # Get from session instead of request
    
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Check if post exists
        cur.execute('SELECT id FROM posts WHERE id = %s', (post_id,))
        if not cur.fetchone():
            cur.close()
            conn.close()
            return jsonify({'error': 'Post not found'}), 404
        
        # Insert new comment
        cur.execute(
            'INSERT INTO comments (post_id, user_id, content) VALUES (%s, %s, %s) RETURNING id, post_id, user_id, content, created_at',
            (post_id, user_id, content)
        )
        
        comment = cur.fetchone()
        
        # Get username for response
        cur.execute('SELECT username FROM users WHERE id = %s', (user_id,))
        user = cur.fetchone()
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({'message': 'Comment created successfully', 'comment': {
            'id': comment['id'],
            'post_id': comment['post_id'],
            'user_id': comment['user_id'],
            'username': user['username'],
            'content': comment['content'],
            'created_at': str(comment['created_at']),
            'created_at_display': comment['created_at'].strftime('%B %d, %Y at %H:%M')
            }}), 201
        
    except Exception:
        current_app.logger.exception('Error creating comment')
        return jsonify({'error': 'An unexpected error occurred'}), 500
    
@comments_bp.route('/posts/<int:post_id>/comments', methods=['GET'])
def get_comments(post_id):
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Check if post exists
        cur.execute('SELECT id FROM posts WHERE id = %s', (post_id,))
        if not cur.fetchone():
            cur.close()
            conn.close()
            return jsonify({'error': 'Post not found'}), 404
        
        # Retrieve comments for the post
        cur.execute(
            '''
            SELECT comments.id, comments.content, comments.created_at, users.username, users.id AS user_id
            FROM comments
            JOIN users ON comments.user_id = users.id
            WHERE comments.post_id = %s
            ORDER BY comments.created_at ASC
            ''',
            (post_id,)
        )
        
        comments = cur.fetchall()
        cur.close()
        conn.close()
        
        comments_list = [{
            'id': comment['id'],
            'content': comment['content'],
            'created_at': comment['created_at'],
            'username': comment['username'],
            'user_id': comment['user_id']
        } for comment in comments]
        
        return jsonify({'comments': comments_list}), 200
        
    except Exception:
        current_app.logger.exception('Error fetching comments')
        return jsonify({'error': 'An unexpected error occurred'}), 500


@comments_bp.route('/comments/<int:comment_id>', methods=['PUT'])
def update_comment(comment_id):
    if 'user_id' not in session:
        return jsonify({'error': 'You must be logged in to edit a comment'}), 401

    data = request.get_json(silent=True)
    raw_content = data.get('content') if isinstance(data, dict) else None
    content = raw_content.strip() if isinstance(raw_content, str) else ''
    if not content:
        return jsonify({'error': 'Content is required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor()

        cur.execute('SELECT user_id FROM comments WHERE id = %s', (comment_id,))
        comment = cur.fetchone()
        if not comment:
            cur.close()
            conn.close()
            return jsonify({'error': 'Comment not found'}), 404

        if comment['user_id'] != session['user_id']:
            cur.close()
            conn.close()
            return jsonify({'error': 'You can only edit your own comments'}), 403

        cur.execute(
            '''
            UPDATE comments
            SET content = %s
            WHERE id = %s
            RETURNING id, post_id, user_id, content, created_at
            ''',
            (content, comment_id)
        )
        updated = cur.fetchone()
        conn.commit()
        cur.close()
        conn.close()

        return jsonify({
            'message': 'Comment updated successfully',
            'comment': {
                'id': updated['id'],
                'post_id': updated['post_id'],
                'user_id': updated['user_id'],
                'content': updated['content'],
                'created_at': str(updated['created_at']),
                'created_at_display': updated['created_at'].strftime('%B %d, %Y at %H:%M'),
            }
        }), 200

    except Exception:
        current_app.logger.exception('Error updating comment %s', comment_id)
        return jsonify({'error': 'An unexpected error occurred'}), 500


@comments_bp.route('/comments/<int:comment_id>', methods=['DELETE'])
def delete_comment(comment_id):
    if 'user_id' not in session:
        return jsonify({'error': 'You must be logged in to delete a comment'}), 401

    try:
        conn = get_db_connection()
        cur = conn.cursor()

        cur.execute('SELECT user_id FROM comments WHERE id = %s', (comment_id,))
        comment = cur.fetchone()
        if not comment:
            cur.close()
            conn.close()
            return jsonify({'error': 'Comment not found'}), 404

        if comment['user_id'] != session['user_id']:
            cur.close()
            conn.close()
            return jsonify({'error': 'You can only delete your own comments'}), 403

        cur.execute('DELETE FROM comments WHERE id = %s', (comment_id,))
        conn.commit()
        cur.close()
        conn.close()

        return jsonify({'message': 'Comment deleted successfully'}), 200

    except Exception:
        current_app.logger.exception('Error deleting comment %s', comment_id)
        return jsonify({'error': 'An unexpected error occurred'}), 500