"""File storage service for LabCore.

Supports both local filesystem and Supabase Storage backend.
Backend is configured via STORAGE_BACKEND ('supabase' or 'local').
"""
import logging
import mimetypes
import os
import uuid
from typing import Optional

from flask import current_app
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

try:
    from supabase import create_client, Client
except ImportError:
    create_client = None
    Client = None

logger = logging.getLogger(__name__)

# Upload rules. These mirror the Supabase bucket settings (file size limit and
# allowed MIME types); keep the two in step, or Supabase rejects files the app
# accepted. The same rules apply with the local backend.
MAX_UPLOAD_BYTES = 500 * 1024
MAX_UPLOAD_LABEL = '500 KB'

_DOCUMENT_TYPES = frozenset({
    'application/pdf', 'image/jpeg', 'image/png', 'application/msword',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
})
# Supabase bucket → allowed MIME types (None = any).
BUCKET_MIME_TYPES = {
    'avatars': frozenset({'image/jpeg', 'image/png', 'image/gif'}),
    'logos': frozenset({'image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/svg+xml'}),
    'msds': _DOCUMENT_TYPES,
    'bills': _DOCUMENT_TYPES,
    'task_attachments': None,
}
_EXTENSION_TYPES = {
    'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png', 'gif': 'image/gif', 'webp': 'image/webp',
    'svg': 'image/svg+xml', 'pdf': 'application/pdf', 'doc': 'application/msword',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
}
_TYPE_NAMES = {
    'image/jpeg': 'JPG', 'image/png': 'PNG', 'image/gif': 'GIF', 'image/webp': 'WEBP', 'image/svg+xml': 'SVG',
    'application/pdf': 'PDF', 'application/msword': 'Word',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'Word',
}


def _content_type(filename: str, given: str | None = None) -> str:
    """MIME type from the extension first (browsers often send octet-stream for Word files)."""
    ext = os.path.splitext(filename or '')[1].lower().lstrip('.')
    return (_EXTENSION_TYPES.get(ext) or (given or '').split(';')[0].strip().lower()
            or mimetypes.guess_type(filename or '')[0] or 'application/octet-stream')


def _type_list(types) -> str:
    names = list(dict.fromkeys(_TYPE_NAMES.get(t, t) for t in sorted(types, key=lambda t: _TYPE_NAMES.get(t, t))))
    return ', '.join(names[:-1]) + ' or ' + names[-1] if len(names) > 1 else names[0]


class StorageService:
    """Manage uploads using local filesystem or Supabase Storage."""

    BUCKETS = {
        'avatars': 'avatars',
        'logos': 'logos',
        'msds': 'msds',
        'coa': 'msds',                        # certificates of analysis, beside the safety sheets
        'bills': 'bills',
        'supplier_invoices': 'bills',
        'vendor_documents': 'bills',          # private; streamed through the server only
        'task_attachments': 'task_attachments',
    }

    CONFIG = {
        'avatars': {'path_prefix': '{id}'},
        'logos': {'path_prefix': '{id}'},
        'msds': {'path_prefix': '{id}'},
        'coa': {'path_prefix': '{id}'},
        'bills': {'path_prefix': '{id}'},
        'supplier_invoices': {'path_prefix': '{id}'},
        'vendor_documents': {'path_prefix': '{id}'},
        'task_attachments': {'path_prefix': '{id}'},
    }

    PRIVATE = {'supplier_invoices', 'vendor_documents', 'coa'}

    @staticmethod
    def upload_problem(file: FileStorage, bucket_type: str) -> Optional[str]:
        """Why ``file`` cannot go to ``bucket_type``'s bucket, as a sentence for the user; None if it can."""
        if not file or not file.filename:
            return 'Choose a file to upload.'
        file.seek(0, os.SEEK_END)
        size = file.tell()
        file.seek(0)
        if size == 0:
            return 'The file is empty.'
        if size > MAX_UPLOAD_BYTES:
            return f'Files can be at most {MAX_UPLOAD_LABEL}. This one is {size / 1024:,.0f} KB.'
        allowed = BUCKET_MIME_TYPES.get(StorageService.BUCKETS.get(bucket_type, ''))
        if allowed is not None and _content_type(file.filename, file.content_type) not in allowed:
            return f'Upload a {_type_list(allowed)} file.'
        return None

    @staticmethod
    def _is_supabase() -> bool:
        backend = (
            current_app.config.get('STORAGE_BACKEND')
            if current_app
            else os.getenv('STORAGE_BACKEND', 'local')
        )
        return str(backend).lower() == 'supabase'

    @staticmethod
    def _get_supabase_client() -> Optional[Client]:
        if create_client is None:
            logger.error('supabase-py package is not installed.')
            return None

        url = (
            current_app.config.get('SUPABASE_URL')
            if current_app
            else os.getenv('SUPABASE_URL')
        )
        key = (
            current_app.config.get('SUPABASE_SERVICE_ROLE_KEY')
            if current_app
            else os.getenv('SUPABASE_SERVICE_ROLE_KEY') or os.getenv('SUPABASE_KEY')
        )
        if not url or not key:
            logger.error('Supabase URL or Service Role Key is missing in configuration.')
            return None

        try:
            return create_client(url, key)
        except Exception as exc:
            logger.error(f'Failed to initialize Supabase client: {exc}')
            return None

    @staticmethod
    def _base_dir(bucket_type: str | None = None) -> str:
        if bucket_type in StorageService.PRIVATE:
            private_folder = current_app.config.get('PRIVATE_UPLOAD_FOLDER')
            if private_folder:
                return private_folder
            return os.path.join(current_app.instance_path, 'private_uploads')
        upload_folder = current_app.config.get('UPLOAD_FOLDER') if current_app else None
        if upload_folder:
            return upload_folder
        return os.path.join(os.getcwd(), 'app', 'static', 'uploads')

    @staticmethod
    def _generate_path(bucket_type: str, entity_id: str, filename: str) -> str:
        ext = os.path.splitext(filename)[1].lower()
        unique_name = f"{uuid.uuid4()}{ext}"
        prefix = StorageService.CONFIG.get(bucket_type, {}).get('path_prefix', '{id}').format(id=entity_id)
        return f"{bucket_type}/{prefix}/{unique_name}"

    @staticmethod
    def _to_supabase_path(bucket_type: str, path: str) -> str:
        """Strip bucket_type prefix if present for Supabase bucket sub-path."""
        if path.startswith(f"{bucket_type}/"):
            return path[len(bucket_type) + 1:]
        return path

    @staticmethod
    def upload_file(file: FileStorage, bucket_type: str, entity_id: str) -> Optional[str]:
        """Save a file and return its relative storage path."""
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

        problem = StorageService.upload_problem(file, bucket_type)
        if problem:
            logger.warning(f'Upload refused for [{bucket_type}] {filename}: {problem}')
            return None

        file.seek(0)
        file_content = file.read()
        file.seek(0)
        if not file_content:
            logger.warning('File content is empty')
            return None

        relative_path = StorageService._generate_path(bucket_type, entity_id, filename)

        # ── Supabase Backend ────────────────────────────────────────────────
        if StorageService._is_supabase():
            client = StorageService._get_supabase_client()
            if not client:
                logger.error('Cannot upload to Supabase: client unavailable')
                return None

            supabase_path = StorageService._to_supabase_path(bucket_type, relative_path)
            content_type = _content_type(filename, file.content_type)
            try:
                client.storage.from_(StorageService.BUCKETS[bucket_type]).upload(
                    path=supabase_path,
                    file=file_content,
                    file_options={"content-type": content_type, "upsert": "true"}
                )
                logger.info(f'Uploaded file to Supabase [{bucket_type}/{supabase_path}]')
                return relative_path
            except Exception as exc:
                logger.error(f'Supabase upload failed for [{bucket_type}/{supabase_path}]: {exc}')
                return None

        # ── Local Filesystem Backend ────────────────────────────────────────
        destination = os.path.join(StorageService._base_dir(bucket_type), relative_path)
        os.makedirs(os.path.dirname(destination), exist_ok=True)

        try:
            with open(destination, 'wb') as fh:
                fh.write(file_content)
            logger.info(f'Uploaded file to local disk {destination}')
            return relative_path
        except OSError as exc:
            logger.error(f'File write failed for {destination}: {exc}')
            return None

    @staticmethod
    def get_url(bucket_type: str, path: str, expires_in: int = 3600) -> Optional[str]:
        """Return a browser-accessible URL for a stored file."""
        if not path or bucket_type not in StorageService.BUCKETS:
            return None

        # If already a full URL, return directly
        if path.startswith('http://') or path.startswith('https://'):
            return path

        if '..' in path:
            logger.warning(f'Invalid path traversal attempt: {path}')
            return None

        # ── Supabase Backend ────────────────────────────────────────────────
        if StorageService._is_supabase():
            supabase_path = StorageService._to_supabase_path(bucket_type, path)
            supabase_url = (
                current_app.config.get('SUPABASE_URL')
                if current_app
                else os.getenv('SUPABASE_URL')
            )

            # Public buckets (avatars, logos) can be constructed directly or via client
            if bucket_type in {'avatars', 'logos'}:
                client = StorageService._get_supabase_client()
                if client:
                    try:
                        res = client.storage.from_(StorageService.BUCKETS[bucket_type]).get_public_url(supabase_path)
                        if res:
                            return res
                    except Exception as exc:
                        logger.warning(f'Failed get_public_url from client: {exc}')

                if supabase_url:
                    clean_url = supabase_url.rstrip('/')
                    return f"{clean_url}/storage/v1/object/public/{bucket_type}/{supabase_path}"
                return None

            # Private buckets (msds, bills, task_attachments) require signed URLs
            client = StorageService._get_supabase_client()
            if not client:
                return None

            try:
                signed_res = client.storage.from_(StorageService.BUCKETS[bucket_type]).create_signed_url(
                    supabase_path, expires_in
                )
                if isinstance(signed_res, dict):
                    return signed_res.get('signedURL') or signed_res.get('signedUrl')
                if isinstance(signed_res, str):
                    return signed_res
                return None
            except Exception as exc:
                logger.warning(f'Failed to get Supabase URL for [{bucket_type}/{supabase_path}]: {exc}')
                return None

        # ── Local Filesystem Backend ────────────────────────────────────────
        if bucket_type in StorageService.PRIVATE:
            return None
        if path.startswith('/') or path.startswith('\\'):
            logger.warning(f'Invalid path traversal attempt: {path}')
            return None

        return f'/static/uploads/{path}'

    @staticmethod
    def download_file(bucket_type: str, path: str) -> Optional[bytes]:
        """Read a file and return its contents."""
        if not path or bucket_type not in StorageService.BUCKETS:
            return None
        if '..' in path:
            logger.warning(f'Invalid path traversal attempt: {path}')
            return None

        # ── Supabase Backend ────────────────────────────────────────────────
        if StorageService._is_supabase():
            client = StorageService._get_supabase_client()
            if not client:
                return None

            supabase_path = StorageService._to_supabase_path(bucket_type, path)
            try:
                return client.storage.from_(StorageService.BUCKETS[bucket_type]).download(supabase_path)
            except Exception as exc:
                logger.warning(f'Supabase download error for [{bucket_type}/{supabase_path}]: {exc}')
                return None

        # ── Local Filesystem Backend ────────────────────────────────────────
        if path.startswith('/') or path.startswith('\\'):
            logger.warning(f'Invalid path traversal attempt: {path}')
            return None

        full_path = os.path.join(StorageService._base_dir(bucket_type), path)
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
        """Delete a file from storage if it exists."""
        if not path or bucket_type not in StorageService.BUCKETS:
            return False
        if '..' in path:
            logger.warning(f'Invalid path traversal attempt: {path}')
            return False

        # ── Supabase Backend ────────────────────────────────────────────────
        if StorageService._is_supabase():
            client = StorageService._get_supabase_client()
            if not client:
                return False

            supabase_path = StorageService._to_supabase_path(bucket_type, path)
            try:
                client.storage.from_(StorageService.BUCKETS[bucket_type]).remove([supabase_path])
                logger.info(f'Deleted Supabase file [{bucket_type}/{supabase_path}]')
                return True
            except Exception as exc:
                logger.warning(f'Delete error in Supabase for [{bucket_type}/{supabase_path}]: {exc}')
                return False

        # ── Local Filesystem Backend ────────────────────────────────────────
        if path.startswith('/') or path.startswith('\\'):
            logger.warning(f'Invalid path traversal attempt: {path}')
            return False

        full_path = os.path.join(StorageService._base_dir(bucket_type), path)
        try:
            if os.path.exists(full_path):
                os.remove(full_path)
            return True
        except OSError as exc:
            logger.warning(f'Delete error for {full_path}: {exc}')
            return False

    @staticmethod
    def validate_file(file: FileStorage, allowed_extensions: set, max_size_mb: float = MAX_UPLOAD_BYTES / 1024 / 1024) -> bool:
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
