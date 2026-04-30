"""
app/services/storage.py — Modular file management service using Supabase Storage.
"""
import os
import uuid
from typing import Optional, Union
from werkzeug.utils import secure_filename
from werkzeug.datastructures import FileStorage
from app.supabase_client import supabase

class StorageService:
    """
    Service for managing file uploads to Supabase Storage.
    Supports public and private buckets with structured pathing.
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
        """Generate a structured file path: {bucket}/{entity_id}/{uuid}_{filename}"""
        ext = os.path.splitext(filename)[1]
        unique_name = f"{uuid.uuid4()}{ext}"
        prefix = StorageService.CONFIG[bucket_type]['path_prefix'].format(id=entity_id)
        return f"{prefix}/{unique_name}"

    @staticmethod
    def upload_file(file: FileStorage, bucket_type: str, entity_id: str) -> Optional[str]:
        """
        Upload a file to Supabase and return the relative path.
        """
        if bucket_type not in StorageService.BUCKETS:
            raise ValueError(f"Invalid bucket type: {bucket_type}")

        bucket_name = StorageService.BUCKETS[bucket_type]
        filename = secure_filename(file.filename)
        path = StorageService._generate_path(bucket_type, entity_id, filename)
        
        # Read file content and reset pointer
        file.seek(0)
        file_content = file.read()
        file.seek(0)
        
        try:
            # Upload to Supabase
            # Note: We use the service role client from app.supabase_client.supabase
            print(f"Attempting Supabase upload to bucket '{bucket_name}' at path '{path}'")
            res = supabase.storage.from_(bucket_name).upload(
                path=path,
                file=file_content,
                file_options={"content-type": file.content_type, "x-upsert": "true"}
            )
            
            # For supabase-py v2.x, the response might be a storage response object
            # or a simple dict. 
            print(f"Supabase upload response: {res}")
            
            # Some versions return a response object with an error attribute
            if hasattr(res, 'error') and res.error:
                print(f"Supabase storage error attribute found: {res.error}")
                return None
            
            # If it's a dict, check for error key
            if isinstance(res, dict) and 'error' in res:
                print(f"Supabase storage error key found in dict: {res['error']}")
                return None
                
            return path
        except Exception as e:
            import traceback
            print(f"Supabase upload exception: {e}")
            traceback.print_exc()
            return None

    @staticmethod
    def get_url(bucket_type: str, path: str, expires_in: int = 3600) -> Optional[str]:
        """
        Get a public or signed URL for a file.
        """
        if not path:
            return None
            
        if bucket_type not in StorageService.BUCKETS:
            return None

        bucket_name = StorageService.BUCKETS[bucket_type]
        is_public = StorageService.CONFIG[bucket_type]['public']

        try:
            # Note: We use the service role client from app.supabase_client.supabase
            if is_public:
                res = supabase.storage.from_(bucket_name).get_public_url(path)
                # Some versions return a string, others an object with publicURL
                if isinstance(res, str):
                    return res
                return res.get('publicURL') or res.get('public_url')
            else:
                # Signed URL for private buckets
                res = supabase.storage.from_(bucket_name).create_signed_url(path, expires_in)
                if isinstance(res, str):
                    return res
                return res.get('signedURL') or res.get('signed_url')
        except Exception as e:
            print(f"URL generation error: {e}")
            return None

    @staticmethod
    def delete_file(bucket_type: str, path: str) -> bool:
        """
        Delete a file from Supabase Storage.
        """
        if not path or bucket_type not in StorageService.BUCKETS:
            return False

        bucket_name = StorageService.BUCKETS[bucket_type]
        try:
            supabase.storage.from_(bucket_name).remove([path])
            return True
        except Exception as e:
            print(f"Delete error: {e}")
            return False

    @staticmethod
    def validate_file(file: FileStorage, allowed_extensions: set, max_size_mb: int = 5) -> bool:
        """
        Validate file type and size.
        """
        if not file:
            return False
            
        # Check extension
        ext = os.path.splitext(file.filename)[1].lower().replace('.', '')
        if ext not in allowed_extensions:
            return False
            
        # Check size (approximate since we haven't read it all yet)
        # For more accuracy, we could use file.seek(0, os.SEEK_END) then tell()
        # but Werkzeug FileStorage doesn't always support seek well depending on storage backend
        file.seek(0, os.SEEK_END)
        size = file.tell()
        file.seek(0) # Reset pointer
        
        if size > max_size_mb * 1024 * 1024:
            return False
            
        return True
