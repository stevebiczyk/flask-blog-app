import logging
import os
import uuid
from flask import current_app, has_app_context
from PIL import Image, ImageOps, ImageSequence

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}
MAX_IMAGE_SIZE = (1200, 1200)
PROFILE_IMAGE_SIZE = (400, 400)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _get_static_dir():
    """Resolve the static directory relative to app.root_path (with module fallback)."""
    root = current_app.root_path if has_app_context() else BASE_DIR
    return os.path.realpath(os.path.join(root, 'static'))


def _get_upload_root():
    """Resolve the uploads directory inside static/."""
    return os.path.realpath(os.path.join(_get_static_dir(), 'uploads'))


def init_upload_folders():
    """Create upload directories if they don't exist."""
    upload_root = _get_upload_root()
    os.makedirs(os.path.join(upload_root, 'profiles'), exist_ok=True)
    os.makedirs(os.path.join(upload_root, 'posts'), exist_ok=True)
    logger.info('Upload folders initialized at %s', upload_root)


def allowed_file(filename):
    """Check if file extension is allowed."""
    return (
        isinstance(filename, str)
        and '.' in filename
        and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS
    )


def _flatten_to_rgb(img):
    """Convert an image with transparency or palette modes to RGB on a white background."""
    if img.mode == 'RGB':
        return img
    if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
        rgba = img.convert('RGBA')
        background = Image.new('RGB', rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[3])
        return background
    return img.convert('RGB')


def _preserve_alpha(img):
    """Ensure images with transparency keep an RGBA channel; otherwise use RGB."""
    if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
        return img.convert('RGBA')
    return img.convert('RGB') if img.mode != 'RGB' else img


def _resize_image(img, target_size, crop):
    """Resize an image either by center-cropping (fit) or preserving aspect ratio (thumbnail)."""
    if crop:
        return ImageOps.fit(img, target_size, Image.Resampling.LANCZOS)
    img.thumbnail(target_size, Image.Resampling.LANCZOS)
    return img


def _save_animated_gif(img, filepath, target_size, crop):
    """Resize and save all frames of an animated GIF while preserving timing and looping."""
    frames = []
    durations = []
    default_duration = img.info.get('duration', 100)

    for frame in ImageSequence.Iterator(img):
        rgba = frame.convert('RGBA')
        frames.append(_resize_image(rgba, target_size, crop))
        durations.append(frame.info.get('duration', default_duration))

    frames[0].save(
        filepath,
        format='GIF',
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=img.info.get('loop', 0),
        disposal=2,
        optimize=True,
    )


def _save_image(file, subdir, target_size, crop):
    """Validate, orient, resize, and save an uploaded image under static/uploads/<subdir>/."""
    if not file or not allowed_file(file.filename):
        logger.warning('Image validation failed for filename: %r', getattr(file, 'filename', None))
        return None

    filepath = None
    try:
        init_upload_folders()
        ext = file.filename.rsplit('.', 1)[1].lower()
        if ext == 'jpeg':
            ext = 'jpg'

        filename = f'{uuid.uuid4().hex}.{ext}'
        upload_dir = os.path.join(_get_upload_root(), subdir)
        filepath = os.path.join(upload_dir, filename)

        if hasattr(file, 'seek'):
            file.seek(0)

        with Image.open(file) as img:
            if ext == 'gif' and getattr(img, 'is_animated', False):
                _save_animated_gif(img, filepath, target_size, crop)
            else:
                img = ImageOps.exif_transpose(img)

                if ext == 'jpg':
                    img = _resize_image(_flatten_to_rgb(img), target_size, crop)
                    img.save(filepath, format='JPEG', quality=85, optimize=True)
                elif ext == 'png':
                    img = _resize_image(_preserve_alpha(img), target_size, crop)
                    img.save(filepath, format='PNG', optimize=True)
                elif ext == 'webp':
                    img = _resize_image(_preserve_alpha(img), target_size, crop)
                    img.save(filepath, format='WEBP', quality=85)
                elif ext == 'gif':
                    img = _resize_image(_preserve_alpha(img), target_size, crop)
                    img.save(filepath, format='GIF', optimize=True)

        if not os.path.isfile(filepath) or os.path.getsize(filepath) == 0:
            logger.error('Image file was not written properly: %s', filepath)
            if os.path.exists(filepath):
                os.remove(filepath)
            return None

        logger.info('Saved %s image: %s (%d bytes)', subdir, filename, os.path.getsize(filepath))
        return f'uploads/{subdir}/{filename}'

    except Exception:
        logger.exception('Error saving %s image', subdir)
        if filepath and os.path.isfile(filepath):
            try:
                os.remove(filepath)
            except OSError:
                logger.warning('Failed to clean up partial image file: %s', filepath)
        return None


def save_profile_image(file):
    """Save and center-crop a profile picture."""
    return _save_image(file, 'profiles', PROFILE_IMAGE_SIZE, crop=True)


def save_post_image(file):
    """Save and resize a post cover image preserving aspect ratio."""
    return _save_image(file, 'posts', MAX_IMAGE_SIZE, crop=False)


def delete_image(image_path):
    """Safely delete an uploaded image file, enforcing containment inside static/uploads/."""
    if not image_path or not isinstance(image_path, str):
        return True

    try:
        static_dir = _get_static_dir()
        upload_root = _get_upload_root()
        full_path = os.path.realpath(os.path.join(static_dir, image_path))

        # Ensure resolved path stays strictly inside static/uploads/
        if os.path.commonpath([upload_root, full_path]) != upload_root or full_path == upload_root:
            logger.warning('Blocked image deletion outside uploads directory: %r', image_path)
            return False

        if os.path.isfile(full_path):
            os.remove(full_path)
            logger.info('Deleted image: %s', full_path)
        else:
            logger.info('Image not found for deletion: %s', full_path)
        return True

    except (ValueError, OSError):
        logger.exception('Error deleting image: %r', image_path)
        return False
