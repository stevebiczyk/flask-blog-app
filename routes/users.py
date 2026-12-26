from flask import Blueprint, request, jsonify, session, current_app
from db.connection import get_db_connection
import bcrypt
import psycopg2
import re
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from utils.image_handler import save_profile_image, delete_image

users_bp = Blueprint('users', __name__)

USERNAME_RE = re.compile(r'^[A-Za-z0-9_.-]{3,50}$')
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')

@users_bp.route('/register', methods=['POST'])
def register():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Invalid request body'}), 400

    username = data.get('username')
    email = data.get('email')
    password = data.get('password')

    if not isinstance(username, str) or not isinstance(email, str) or not isinstance(password, str):
        return jsonify({'error': 'Username, email, and password are required'}), 400

    username = username.strip()
    email = email.strip().lower()

    if not username or not email or not password:
        return jsonify({'error': 'Username, email, and password are required'}), 400

    if not USERNAME_RE.match(username):
        return jsonify({'error': 'Username must be 3-50 characters and contain only letters, numbers, underscores, dots, or hyphens'}), 400

    if len(email) > 255 or not EMAIL_RE.match(email):
        return jsonify({'error': 'Please enter a valid email address'}), 400

    if len(password) < 8:
        return jsonify({'error': 'Password must be at least 8 characters long'}), 400

    # Hash password
    password_hash = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

    conn = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # Insert user
        cur.execute(
            'INSERT INTO users (username, email, password_hash) VALUES (%s, %s, %s) RETURNING id, username, email, created_at',
            (username, email, password_hash)
        )

        user = cur.fetchone()
        conn.commit()
        cur.close()
        conn.close()

        return jsonify({
            'message': 'User registered successfully',
            'user': {
                'id': user['id'],
                'username': user['username'],
                'email': user['email'],
                'created_at': str(user['created_at'])
            }
        }), 201

    except psycopg2.errors.UniqueViolation:
        if conn:
            conn.rollback()
            conn.close()
        return jsonify({'error': 'Username or email is already registered'}), 409

    except Exception:
        if conn:
            conn.rollback()
            conn.close()
        current_app.logger.exception('Error registering user')
        return jsonify({'error': 'An unexpected error occurred. Please try again.'}), 500
    
@users_bp.route('/login', methods=['POST'])
def login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Invalid request body'}), 400

    username = data.get('username')
    password = data.get('password')

    if not isinstance(username, str) or not isinstance(password, str):
        return jsonify({'error': 'Username and password are required'}), 400

    username = username.strip()
    if not username or not password:
        return jsonify({'error': 'Username and password are required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor()

        # Find user by username
        cur.execute('SELECT id, username, password_hash FROM users WHERE username = %s', (username,))
        user = cur.fetchone()
        cur.close()
        conn.close()

        # Verify password and store session
        if user and bcrypt.checkpw(password.encode('utf-8'), user['password_hash'].encode('utf-8')):
            session['user_id'] = user['id']
            session['username'] = user['username']
            return jsonify({'message': 'Login successful'}), 200

        return jsonify({'error': 'Invalid username or password'}), 401

    except Exception:
        current_app.logger.exception('Error during login')
        return jsonify({'error': 'An unexpected error occurred. Please try again.'}), 500
    
@users_bp.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({'message': 'Logged out successfully'}), 200

@users_bp.route('/me', methods=['GET'])
def get_current_user():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('SELECT id, username, email, profile_image, created_at FROM users WHERE id = %s', (session['user_id'],))
        user = cur.fetchone()
        cur.close()
        conn.close()
        
        if not user:
            return jsonify({'error': 'User not found'}), 404
        
        return jsonify({'user': user}), 200
    
    except Exception:
        current_app.logger.exception('Error fetching current user')
        return jsonify({'error': 'An unexpected error occurred'}), 500


@users_bp.route('/users', methods=['GET'])
def get_users():
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('SELECT id, username, profile_image, created_at FROM users ORDER BY created_at DESC')
        users = cur.fetchall()
        cur.close()
        conn.close()
        
        return jsonify({'users': users})
        
    except Exception:
        current_app.logger.exception('Error fetching users')
        return jsonify({'error': 'An unexpected error occurred'}), 500

@users_bp.route('/profile/upload_image', methods=['POST'])
def upload_profile_image():
    """Handle profile image upload"""
    # Check if user is authenticated
    if 'user_id' not in session:
        return jsonify({'error': 'You must be logged in to upload a profile image'}), 401
    
    if 'profile_image' not in request.files:
        return jsonify({'error': 'No file uploaded'}), 400
    
    file = request.files['profile_image']
    
    if file.filename == '':
        return jsonify({'error': 'No file selected'}), 400
    
    #  File size validation (5MB limit)
    file.seek(0, 2) 
    file_size = file.tell()
    file.seek(0) 
    
    if file_size > 5 * 1024 * 1024:
        return jsonify({'error': 'File too large. Maximum size is 5MB'}), 400
    
    user_id = session['user_id']
    
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Get current profile image (to delete old one)
        cur.execute('SELECT profile_image FROM users WHERE id = %s', (user_id,))
        user = cur.fetchone()
        old_profile_image = user['profile_image'] if user else None
        
        # Save new profile image
        image_path = save_profile_image(file)
        
        if not image_path:
            cur.close()
            conn.close()
            return jsonify({'error': 'Failed to save image. Please check file format and try again.'}), 400
        
        # Update user's profile_image in database
        cur.execute(
            'UPDATE users SET profile_image = %s WHERE id = %s',
            (image_path, user_id)
        )
        conn.commit()
        
        # Delete old image AFTER successful database update
        if old_profile_image:
            delete_image(old_profile_image)
        
        cur.close()
        conn.close()
        
        return jsonify({
            'message': 'Profile image updated successfully',
            'image_path': image_path
        }), 200
        
    except Exception:
        current_app.logger.exception('Error uploading profile image')
        
        # Clean up the uploaded file if database update fails
        if 'image_path' in locals() and image_path:
            delete_image(image_path)
        
        return jsonify({'error': 'Server error occurred. Please try again.'}), 500

# @users_bp.route('/me', methods=['GET'])
# def get_current_user():
#     if 'user_id' not in session:
#         return jsonify({'error': 'Not logged in'}), 401
    
#     try:
#         conn = get_db_connection()
#         cur = conn.cursor()
#         cur.execute('SELECT id, username, email, created_at FROM users WHERE id = %s', (session['user_id'],))
#         user = cur.fetchone()
#         cur.close()
#         conn.close()
        
#         if not user:
#             return jsonify({'error': 'User not found'}), 404
        
#         return jsonify({'user': user}), 200
    
#     except Exception as e:
#         return jsonify({'error': str(e)}), 500


# @users_bp.route('/users', methods=['GET'])
# def get_users():
#     try:
#         conn = get_db_connection()
#         cur = conn.cursor()
#         cur.execute('SELECT id, username, email, created_at FROM users ORDER BY created_at DESC')
#         users = cur.fetchall()
#         cur.close()
#         conn.close()
        
#         return jsonify({'users': users})
        
#     except Exception as e:
#         return jsonify({'error': str(e)}), 500
    
# @users_bp.route('/profile/upload_image', methods=['POST'])
# def upload_profile_image():
#     """ Upload or update profile picture """
#     # Check if user is authenticated
#     if 'user_id' not in session:
#         return jsonify({'error': 'You must be logged in to upload a profile image'}), 401
    
#     if 'profile_image' not in request.files:
#         return jsonify({'error': 'No image file provided'}), 400
    
#     file = request.files['profile_image']
    
#     if file.filename == '':
#         return jsonify({'error': 'No file selected'}), 400
    
#     try:
#         # Save and process the profile image
#         image_path = save_profile_image(file)
        
#         if not image_path:
#             return jsonify({'error': 'Invalid image file type'}), 400
        
#         conn = get_db_connection()
#         cur = conn.cursor()
        
#         # Get current profile image to delete if exists
#         cur.execute('SELECT profile_image FROM users WHERE id = %s', (session['user_id'],))
#         user = cur.fetchone()
#         old_image = user['profile_image'] if user else None
        
#         # Update user's profile image path in the database
#         cur.execute(
#             'UPDATE users SET profile_image = %s WHERE id = %s',
#             (image_path, session['user_id'])
#         )
        
#         conn.commit()
#         cur.close()
#         conn.close()
        
#         # Delete old profile image file if it exists
#         if old_image:
#             delete_image(old_image)
        
#         return jsonify({
#             'message': 'Profile picture updated successfully',
#             'image_path': f"/{image_path}"
#         }), 200
        
#     except Exception as e:
#         return jsonify({'error': str(e)}), 500
    