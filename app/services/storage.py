"""
app/services/storage.py — Modular file management service using Supabase Storage.

Uses the service_role client which bypasses RLS policies.
All access control is handled by Flask RBAC decorators on the routes.
"""
import logging
import os
import uuid
from typing import Optional, Union
from werkzeug.utils import secure_filename
from werkzeug.datastructures import FileStorage

logger = logging.getLogger(__name__)


def _get_storage_client():
    """
    Get a Supabase client configured for storage operations.
    Uses the service_role key to bypass RLS on storage.objects.
    """
    from app.supabase_client import get_supabase
    return get_supabase()


class StorageService:
    """
    Service for managing file uploads to Supabase Storage.
    Supports public and private buckets with structured pathing.
    
    Architecture note: This service runs server-side in Flask and uses the
    service_role key.  RLS is bypassed.  All authorization is enforced by
    Flask route decorators (login_required, permission_required, etc.)
    BEFORE this service is ever called.
    """
    
    # Bucket names as defined in Supabase
    BUCKETS = {
        'avatars': 'avatars',
        'logos': 'org-logos',
        'msds': 'msds',
        'bills': 'bills'
    }

    # Configuration for buckets: path_prefix should be relative to the bucket
    CONFIG = {
        'avatars': {'public': True, 'path_prefix': '{id}'},
        'logos':   {'public': True, 'path_prefix': '{id}'},
        'msds':    {'public': False, 'path_prefix': '{id}'},
        'bills':   {'public': False, 'path_prefix': '{id}'}
    }

    @staticmethod
    def _generate_path(bucket_type: str, entity_id: str, filename: str) -> str:
        """Generate a structured file path: {entity_id}/{uuid}_{ext}"""
        ext = os.path.splitext(filename)[1].lower()
        unique_name = f"{uuid.uuid4()}{ext}"
        prefix = StorageService.CONFIG[bucket_type]['path_prefix'].format(id=entity_id)
        return f"{prefix}/{unique_name}"

    @staticmethod
    def _ensure_bucket_exists(bucket_name: str, is_public: bool = False) -> bool:
        """
        Check if a bucket exists and create it if not.
        Returns True if the bucket is ready, False on error.
        """
        try:
            sb = _get_storage_client()
            # Try to get bucket info
            try:
                sb.storage.get_bucket(bucket_name)
                return True
            except Exception:
                pass
            
            # Bucket doesn't exist — create it
            try:
                sb.storage.create_bucket(
                    bucket_name,
                    options={
                        'public': is_public,
                        'file_size_limit': 10 * 1024 * 1024,  # 10MB
                    }
                )
                logger.info(f"Created storage bucket: {bucket_name}")
                return True
            except Exception as e:
                # Bucket might have been created by another process
                if 'already exists' in str(e).lower() or 'duplicate' in str(e).lower():
                    return True
                logger.error(f"Failed to create bucket '{bucket_name}': {e}")
                return False
        except Exception as e:
            logger.error(f"Bucket check error for '{bucket_name}': {e}")
            return False

    @staticmethod
    def upload_file(file: FileStorage, bucket_type: str, entity_id: str) -> Optional[str]:
        """
        Upload a file to Supabase Storage and return the relative path.
        
        Args:
            file: The Werkzeug FileStorage object from the request
            bucket_type: One of 'avatars', 'logos', 'msds', 'bills'
            entity_id: The ID to namespace the file under (user_id, org_id, etc.)
            
        Returns:
            The relative storage path on success, None on failure.
        """
        if bucket_type not in StorageService.BUCKETS:
            logger.error(f"Invalid bucket type: {bucket_type}")
            return None

        bucket_name = StorageService.BUCKETS[bucket_type]
        is_public = StorageService.CONFIG[bucket_type]['public']
        
        # Validate filename
        if not file or not file.filename:
            logger.warning("No file or filename provided")
            return None
            
        filename = secure_filename(file.filename)
        if not filename:
            logger.warning(f"secure_filename produced empty result from: {file.filename}")
            return None
            
        path = StorageService._generate_path(bucket_type, entity_id, filename)
        
        # Read file content and reset pointer
        file.seek(0)
        file_content = file.read()
        file.seek(0)
        
        if not file_content:
            logger.warning("File content is empty")
            return None

        # Determine content type
        content_type = file.content_type or 'application/octet-stream'

        try:
            sb = _get_storage_client()
            
            # Ensure bucket exists
            StorageService._ensure_bucket_exists(bucket_name, is_public)
            
            logger.info(f"Uploading to bucket '{bucket_name}' at path '{path}' ({len(file_content)} bytes)")
            
            res = sb.storage.from_(bucket_name).upload(
                path=path,
                file=file_content,
                file_options={
                    "content-type": content_type,
                    "x-upsert": "true",
                },
            )
            
            # Check for errors in the response
            if hasattr(res, 'error') and res.error:
                logger.error(f"Supabase storage upload error: {res.error}")
                return None
            
            if isinstance(res, dict) and 'error' in res:
                logger.error(f"Supabase storage upload error (dict): {res['error']}")
                return None

            # Check for statusCode error (common in storage3 responses)
            if isinstance(res, dict) and res.get('statusCode') and res['statusCode'] >= 400:
                logger.error(f"Supabase storage upload HTTP error: {res}")
                return None
                
            logger.info(f"Upload successful: {bucket_name}/{path}")
            return path
            
        except Exception as e:
            error_msg = str(e)
            logger.error(f"Supabase upload exception for {bucket_name}/{path}: {error_msg}")
            
            # Provide actionable guidance for common errors
            if '403' in error_msg or 'Unauthorized' in error_msg or 'row-level security' in error_msg.lower():
                logger.error(
                    "RLS POLICY ERROR: The storage.objects table is blocking this upload. "
                    "Fix: Run the RLS policy SQL in the Supabase SQL Editor. "
                    "See artifacts/supabase_storage_rls_fix.md for the exact SQL."
                )
            elif 'not found' in error_msg.lower() or '404' in error_msg:
                logger.error(
                    f"BUCKET NOT FOUND: The bucket '{bucket_name}' does not exist. "
                    f"Create it in the Supabase Dashboard → Storage."
                )
            
            return None

    @staticmethod
    def get_url(bucket_type: str, path: str, expires_in: int = 3600) -> Optional[str]:
        """
        Get a public or signed URL for a file.
        
        Args:
            bucket_type: One of 'avatars', 'logos', 'msds', 'bills'
            path: The relative storage path returned by upload_file()
            expires_in: Expiry time in seconds for signed URLs (default: 1 hour)
            
        Returns:
            The URL string on success, None on failure.
        """
        if not path:
            return None
            
        if bucket_type not in StorageService.BUCKETS:
            return None

        bucket_name = StorageService.BUCKETS[bucket_type]
        is_public = StorageService.CONFIG[bucket_type]['public']

        try:
            sb = _get_storage_client()
            
            if is_public:
                res = sb.storage.from_(bucket_name).get_public_url(path)
                if isinstance(res, str):
                    return res
                if isinstance(res, dict):
                    return res.get('publicURL') or res.get('publicUrl') or res.get('public_url')
                return str(res) if res else None
            else:
                # Signed URL for private buckets
                res = sb.storage.from_(bucket_name).create_signed_url(path, expires_in)
                if isinstance(res, str):
                    return res
                if isinstance(res, dict):
                    return res.get('signedURL') or res.get('signedUrl') or res.get('signed_url')
                # Some versions return an object with .signed_url attribute
                if hasattr(res, 'signed_url'):
                    return res.signed_url
                return None
        except Exception as e:
            logger.warning(f"URL generation error for {bucket_name}/{path}: {e}")
            return None

    @staticmethod
    def download_file(bucket_type: str, path: str) -> Optional[bytes]:
        """
        Download a private/public storage object as bytes.
        """
        if not path or bucket_type not in StorageService.BUCKETS:
            return None

        bucket_name = StorageService.BUCKETS[bucket_type]
        try:
            sb = _get_storage_client()
            res = sb.storage.from_(bucket_name).download(path)
            if isinstance(res, bytes):
                return res
            if isinstance(res, bytearray):
                return bytes(res)
            if isinstance(res, str):
                return res.encode()
            if hasattr(res, 'content'):
                return res.content
            if hasattr(res, 'read'):
                return res.read()
            return bytes(res) if res else None
        except Exception as e:
            logger.warning(f"Download error for {bucket_name}/{path}: {e}")
            return None

    @staticmethod
    def delete_file(bucket_type: str, path: str) -> bool:
        """
        Delete a file from Supabase Storage.
        
        Returns True if the file was deleted (or didn't exist), False on error.
        """
        if not path or bucket_type not in StorageService.BUCKETS:
            return False

        bucket_name = StorageService.BUCKETS[bucket_type]
        try:
            sb = _get_storage_client()
            sb.storage.from_(bucket_name).remove([path])
            logger.info(f"Deleted file: {bucket_name}/{path}")
            return True
        except Exception as e:
            logger.warning(f"Delete error for {bucket_name}/{path}: {e}")
            return False

    @staticmethod
    def validate_file(file: FileStorage, allowed_extensions: set, max_size_mb: int = 5) -> bool:
        """
        Validate file type and size.
        
        Args:
            file: The Werkzeug FileStorage object
            allowed_extensions: Set of allowed extensions (e.g. {'pdf', 'jpg'})
            max_size_mb: Maximum file size in megabytes
            
        Returns:
            True if the file passes validation, False otherwise.
        """
        if not file or not file.filename:
            return False
            
        # Check extension
        ext = os.path.splitext(file.filename)[1].lower().replace('.', '')
        if ext not in allowed_extensions:
            return False
            
        # Check size
        file.seek(0, os.SEEK_END)
        size = file.tell()
        file.seek(0)  # Reset pointer
        
        if size > max_size_mb * 1024 * 1024:
            return False
        
        if size == 0:
            return False
            
        return True
