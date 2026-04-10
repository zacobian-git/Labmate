"""
Shared utility helpers used across the application.
"""
import os
import uuid

from werkzeug.utils import secure_filename


def save_upload(file_storage, upload_dir: str) -> str:
    """Save a FileStorage object to *upload_dir* with a UUID-prefixed name.
    Returns the full file path."""
    os.makedirs(upload_dir, exist_ok=True)
    filename = f'{uuid.uuid4()}_{secure_filename(file_storage.filename)}'
    path = os.path.join(upload_dir, filename)
    file_storage.save(path)
    return path


def allowed_file(filename: str, allowed: set[str]) -> bool:
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in allowed
