import io
import unittest
from unittest.mock import MagicMock, patch
from werkzeug.datastructures import FileStorage
from flask import Flask

from app.services.storage import StorageService


class StorageServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config['TESTING'] = True
        self.app.config['STORAGE_BACKEND'] = 'local'
        self.app.config['UPLOAD_FOLDER'] = 'app/static/uploads'

    def test_validate_file(self):
        file = FileStorage(
            stream=io.BytesIO(b"dummy image data"),
            filename="avatar.png",
            content_type="image/png"
        )
        self.assertTrue(StorageService.validate_file(file, {'png', 'jpg'}))
        self.assertFalse(StorageService.validate_file(file, {'pdf'}))

    def test_local_get_url(self):
        with self.app.app_context():
            url = StorageService.get_url('avatars', 'avatars/1/test.png')
            self.assertEqual(url, '/static/uploads/avatars/1/test.png')

    @patch('app.services.storage.create_client')
    def test_supabase_get_url_public_bucket(self, mock_create_client):
        self.app.config['STORAGE_BACKEND'] = 'supabase'
        self.app.config['SUPABASE_URL'] = 'https://example.supabase.co'
        self.app.config['SUPABASE_SERVICE_ROLE_KEY'] = 'test-key'

        mock_client = MagicMock()
        mock_create_client.return_value = mock_client
        mock_client.storage.from_().get_public_url.return_value = 'https://example.supabase.co/storage/v1/object/public/avatars/1/test.png'

        with self.app.app_context():
            url = StorageService.get_url('avatars', 'avatars/1/test.png')
            self.assertEqual(url, 'https://example.supabase.co/storage/v1/object/public/avatars/1/test.png')

    @patch('app.services.storage.create_client')
    def test_supabase_upload(self, mock_create_client):
        self.app.config['STORAGE_BACKEND'] = 'supabase'
        self.app.config['SUPABASE_URL'] = 'https://example.supabase.co'
        self.app.config['SUPABASE_SERVICE_ROLE_KEY'] = 'test-key'

        mock_client = MagicMock()
        mock_create_client.return_value = mock_client

        file = FileStorage(
            stream=io.BytesIO(b"fake image data"),
            filename="avatar.png",
            content_type="image/png"
        )

        with self.app.app_context():
            stored_path = StorageService.upload_file(file, 'avatars', 'user_123')
            self.assertIsNotNone(stored_path)
            self.assertTrue(stored_path.startswith('avatars/user_123/'))
            mock_client.storage.from_.assert_called_with('avatars')


if __name__ == '__main__':
    unittest.main()
