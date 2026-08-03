import importlib
import os
import unittest
from unittest.mock import patch

config_module = importlib.import_module('app.config')


class DatabaseUrlConfigTests(unittest.TestCase):
    def test_db_url_does_not_force_sslmode_for_local_urls(self):
        with patch.dict(os.environ, {'DATABASE_URL': 'postgresql://postgres:postgres@localhost:5432/postgres'}, clear=True):
            url = config_module._db_url()
        self.assertIn('postgresql://', url)
        self.assertNotIn('sslmode=require', url)

    def test_db_url_preserves_explicit_sslmode(self):
        with patch.dict(os.environ, {'DATABASE_URL': 'postgresql://postgres:postgres@db.example.com:5432/app?sslmode=disable'}, clear=True):
            url = config_module._db_url()
        self.assertIn('sslmode=disable', url)

    def test_subscription_count_falls_back_for_invalid_or_non_positive_values(self):
        with patch.dict(os.environ, {'RAZORPAY_SUBSCRIPTION_TOTAL_COUNT': 'invalid'}, clear=True):
            self.assertEqual(config_module._positive_int_env('RAZORPAY_SUBSCRIPTION_TOTAL_COUNT', 120), 120)
        with patch.dict(os.environ, {'RAZORPAY_SUBSCRIPTION_TOTAL_COUNT': '0'}, clear=True):
            self.assertEqual(config_module._positive_int_env('RAZORPAY_SUBSCRIPTION_TOTAL_COUNT', 120), 120)


if __name__ == '__main__':
    unittest.main()
