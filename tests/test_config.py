import importlib
import os
import unittest
from unittest.mock import patch

config_module = importlib.import_module('app.config')
from app import create_app


class DatabaseUrlConfigTests(unittest.TestCase):
    def test_db_url_does_not_force_sslmode_for_local_urls(self):
        with patch.dict(os.environ, {'DATABASE_URL': 'postgresql://postgres:postgres@localhost:5432/postgres'}, clear=True):
            url = config_module._db_url()
        self.assertTrue(url.startswith('postgresql+psycopg2://'))
        self.assertNotIn('sslmode=require', url)

    def test_db_url_normalizes_supabase_and_legacy_postgres_schemes(self):
        for raw_url in (
            'postgresql://postgres.project:secret@pooler.example.com:6543/postgres?sslmode=require',
            'postgres://postgres:secret@db.example.com:5432/postgres',
        ):
            with self.subTest(raw_url=raw_url):
                with patch.dict(os.environ, {'DATABASE_URL': raw_url}, clear=True):
                    url = config_module._db_url()
                self.assertTrue(url.startswith('postgresql+psycopg2://'))
                self.assertEqual(url.split('://', 1)[1], raw_url.split('://', 1)[1])

    def test_db_url_preserves_explicit_sslmode(self):
        with patch.dict(os.environ, {'DATABASE_URL': 'postgresql://postgres:postgres@db.example.com:5432/app?sslmode=disable'}, clear=True):
            url = config_module._db_url()
        self.assertIn('sslmode=disable', url)

    def test_subscription_count_falls_back_for_invalid_or_non_positive_values(self):
        with patch.dict(os.environ, {'RAZORPAY_SUBSCRIPTION_TOTAL_COUNT': 'invalid'}, clear=True):
            self.assertEqual(config_module._positive_int_env('RAZORPAY_SUBSCRIPTION_TOTAL_COUNT', 60), 60)
        with patch.dict(os.environ, {'RAZORPAY_SUBSCRIPTION_TOTAL_COUNT': '0'}, clear=True):
            self.assertEqual(config_module._positive_int_env('RAZORPAY_SUBSCRIPTION_TOTAL_COUNT', 60), 60)

    def test_production_app_rejects_missing_secret_database_and_vercel_storage(self):
        base_config = {
            'TESTING': False,
            'SECRET_KEY': 'a' * 48,
            'SQLALCHEMY_DATABASE_URI': 'postgresql+psycopg2://user:pass@host/db',
            'VERCEL': False,
        }
        cases = (
            ({'SECRET_KEY': 'dev-secret-key'}, 'SECRET_KEY'),
            ({'SQLALCHEMY_DATABASE_URI': None}, 'DATABASE_URL'),
            ({'VERCEL': True, 'STORAGE_BACKEND': 'local'}, 'STORAGE_BACKEND=supabase'),
            ({
                'VERCEL': True,
                'STORAGE_BACKEND': 'supabase',
                'SUPABASE_URL': None,
                'SUPABASE_SERVICE_ROLE_KEY': None,
            }, 'SUPABASE_URL'),
        )

        with patch.dict(os.environ, {'FLASK_ENV': 'production'}):
            for overrides, message in cases:
                with self.subTest(message=message):
                    with self.assertRaisesRegex(RuntimeError, message):
                        create_app({**base_config, **overrides})


if __name__ == '__main__':
    unittest.main()
