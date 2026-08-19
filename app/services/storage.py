"""Simple local file storage for LabMate.

Files are stored in the project's upload folder.
"""
import logging
import os
import uuid
from typing import Optional

from flask import current_app
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

logger = logging.getLogger(__name__)


class StorageService:
    """Manage uploads using the local filesystem."""

    BUCKETS = {
        'avatars': 'avatars',
        'logos': 'logos',
        'msds': 'msds',
        'bills': 'bills',
    }

    CONFIG = {
        'avatars': {'path_prefix': '{id}'},
        'logos': {'path_prefix': '{id}'},
        'msds': {'path_prefix': '{id}'},
        'bills': {'path_prefix': '{id}'},
    }

    @staticmethod
    def _base_dir() -> str:
        upload_folder = current_app.config.get('UPLOAD_FOLDER') if current_app else None
        if upload_folder:
            return upload_folder
        return os.path.join(os.getcwd(), 'app', 'static', 'uploads')

    @staticmethod
    def _generate_path(bucket_type: str, entity_id: str, filename: str) -> str:
        ext = os.path.splitext(filename)[1].lower()
        unique_name = f"{uuid.uuid4()}{ext}"
        prefix = StorageService.CONFIG[bucket_type]['path_prefix'].format(id=entity_id)
        return f"{bucket_type}/{prefix}/{unique_name}"

    @staticmethod
    def upload_file(file: FileStorage, bucket_type: str, entity_id: str) -> Optional[str]:
        """Save a file to disk and return the relative path."""
        if bucket_type not in StorageService.BUCKETS:
            logger.error(f'Invalid bucket type: {bucket_type}')
            return None

        if not file or not file.filename:
            logger.warning('No file or filename provided')
            return None

        filename = secure_filename(file.filename)
        if not filename:
            logger.warning(f'secure_filename produced empty result from: {file.filename}')
            return None

        file.seek(0)
        file_content = file.read()
        file.seek(0)
        if not file_content:
            logger.warning('File content is empty')
            return None

        relative_path = StorageService._generate_path(bucket_type, entity_id, filename)
        destination = os.path.join(StorageService._base_dir(), relative_path)
        os.makedirs(os.path.dirname(destination), exist_ok=True)

        try:
            with open(destination, 'wb') as fh:
                fh.write(file_content)
            logger.info(f'Uploaded file to {destination}')
            return relative_path
        except OSError as exc:
            logger.error(f'File write failed for {destination}: {exc}')
            return None

    @staticmethod
    def get_url(bucket_type: str, path: str, expires_in: int = 3600) -> Optional[str]:
        """Return a browser-accessible URL for a stored file."""
        if not path or bucket_type not in StorageService.BUCKETS:
            return None
        if '..' in path or path.startswith('/') or path.startswith('\\'):
            logger.warning(f'Invalid path traversal attempt: {path}')
            return None
        return f'/static/uploads/{path}'

    @staticmethod
    def download_file(bucket_type: str, path: str) -> Optional[bytes]:
        """Read a file from disk and return its contents."""
        if not path or bucket_type not in StorageService.BUCKETS:
            return None
        if '..' in path or path.startswith('/') or path.startswith('\\'):
            logger.warning(f'Invalid path traversal attempt: {path}')
            return None

        full_path = os.path.join(StorageService._base_dir(), path)
        if not os.path.exists(full_path):
            return None

        try:
            with open(full_path, 'rb') as fh:
                return fh.read()
        except OSError as exc:
            logger.warning(f'Download error for {full_path}: {exc}')
            return None

    @staticmethod
    def delete_file(bucket_type: str, path: str) -> bool:
        """Delete a file from disk if it exists."""
        if not path or bucket_type not in StorageService.BUCKETS:
            return False
        if '..' in path or path.startswith('/') or path.startswith('\\'):
            logger.warning(f'Invalid path traversal attempt: {path}')
            return False

        full_path = os.path.join(StorageService._base_dir(), path)
        try:
            if os.path.exists(full_path):
                os.remove(full_path)
            return True
        except OSError as exc:
            logger.warning(f'Delete error for {full_path}: {exc}')
            return False

    @staticmethod
    def validate_file(file: FileStorage, allowed_extensions: set, max_size_mb: int = 5) -> bool:
        """Validate file type and size."""
        if not file or not file.filename:
            return False

        ext = os.path.splitext(file.filename)[1].lower().replace('.', '')
        if ext not in allowed_extensions:
            return False

        file.seek(0, os.SEEK_END)
        size = file.tell()
        file.seek(0)

        if size > max_size_mb * 1024 * 1024:
            return False
        if size == 0:
            return False
        return True
