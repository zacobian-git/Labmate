import os
import unittest
from unittest.mock import MagicMock, patch

from flask import Flask

# Setup test environment variables before importing app
os.environ['AUTO_INIT_DB'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ['SECRET_KEY'] = 'test-secret-key-12345'
os.environ['MAIL_SERVER'] = 'smtp.resend.com'
os.environ['MAIL_PASSWORD'] = 're_test_mock_api_key'
os.environ['MAIL_DEFAULT_SENDER'] = 'test@example.com'

from app import create_app
from app.auth import (
    generate_reset_token,
    generate_verification_token,
    verify_reset_token,
    verify_verification_token,
)
from app.extensions import db
from app.models import Organization, Profile, SystemSettings
from app.services.mailer import (
    _send,
    notify_low_stock,
    notify_new_request,
    notify_po_sent,
    notify_status_change,
    notify_user_invited,
    send_password_reset_email,
    send_test_email,
    send_verification_email,
)


class EmailSystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
        cls.app = create_app()
        cls.app.config['TESTING'] = True
        cls.app.config['WTF_CSRF_ENABLED'] = False

    def setUp(self):
        self.app_context = self.app.app_context()
        self.app_context.push()
        db.create_all()
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.rollback()
        db.session.remove()
        if db.engine.dialect.name == 'sqlite':
            db.drop_all()
        self.app_context.pop()

    # ── Token Tests ───────────────────────────────────────────────────────────

    def test_verification_token_lifecycle(self):
        """Test generating and verifying email verification tokens."""
        email = "researcher@laboratory.org"
        token = generate_verification_token(email)
        self.assertIsInstance(token, str)
        self.assertTrue(len(token) > 20)

        # Valid verification
        verified = verify_verification_token(token, max_age=86400)
        self.assertEqual(verified, email)

        # Invalid token
        self.assertIsNone(verify_verification_token("corrupted.token.value"))

        # Expired token (simulate max_age = -1)
        self.assertIsNone(verify_verification_token(token, max_age=-1))

    def test_password_reset_token_lifecycle(self):
        """Test generating and verifying password reset tokens."""
        email = "pi@laboratory.org"
        token = generate_reset_token(email)
        self.assertIsInstance(token, str)

        # Valid verification
        verified = verify_reset_token(token, max_age=3600)
        self.assertEqual(verified, email)

        # Invalid token
        self.assertIsNone(verify_reset_token("invalid-token-string"))

        # Expired token
        self.assertIsNone(verify_reset_token(token, max_age=-1))

    # ── Mailer Dispatcher Tests ───────────────────────────────────────────────

    @patch('urllib.request.urlopen')
    def test_send_resend_api_success(self, mock_urlopen):
        """Test _send succeeds via Resend HTTP API."""
        mock_resp = MagicMock()
        mock_resp.read.return_value = b'{"id": "msg_12345"}'
        mock_urlopen.return_value.__enter__.return_value = mock_resp

        result = _send(
            subject="Test Subject",
            recipients=["scientist@lab.edu"],
            html="<p>Test Body</p>",
        )
        self.assertTrue(result)
        mock_urlopen.assert_called_once()

    @patch('app.extensions.mail.send')
    @patch('urllib.request.urlopen')
    def test_send_smtp_fallback(self, mock_urlopen, mock_smtp_send):
        """Test _send falls back to SMTP when Resend API raises an error."""
        import urllib.error
        mock_urlopen.side_effect = urllib.error.URLError("Connection refused")

        result = _send(
            subject="Fallback Subject",
            recipients=["scientist@lab.edu"],
            html="<p>Fallback Body</p>",
        )
        self.assertTrue(result)
        mock_smtp_send.assert_called_once()

    # ── Mail Service Function Tests ───────────────────────────────────────────

    @patch('app.services.mailer._send')
    def test_send_verification_and_reset_emails(self, mock_send):
        mock_send.return_value = True
        import uuid
        test_email = f"marie_{uuid.uuid4().hex[:6]}@lab.edu"

        profile = Profile(
            full_name="Dr. Marie Curie",
            email=test_email,
        )
        db.session.add(profile)
        db.session.commit()

        # 1. Verification email
        v_token = generate_verification_token(str(profile.id))
        self.assertTrue(send_verification_email(profile, v_token))
        mock_send.assert_called()
        self.assertIn("Verify your email address", mock_send.call_args[1]['subject'])

        # 2. Reset password email
        r_token = generate_reset_token(profile.email)
        self.assertTrue(send_password_reset_email(profile, r_token))
        self.assertIn("Reset your LABCORE password", mock_send.call_args[1]['subject'])

        # 3. User invited email
        self.assertTrue(notify_user_invited(f"new_{uuid.uuid4().hex[:6]}@lab.edu", "Admin", "BioLab", temp_password="TempPassword123!"))

        # 4. Test email
        self.assertTrue(send_test_email("admin@lab.edu"))

    # ── Route Integration Tests ───────────────────────────────────────────────

    def test_verify_email_endpoint_success(self):
        """Test /verify-email/<token> marks profile verified in database."""
        import uuid
        test_email = f"boyle_{uuid.uuid4().hex[:6]}@lab.edu"

        profile = Profile(
            full_name="Robert Boyle",
            email=test_email,
            is_verified=False,
        )
        db.session.add(profile)
        db.session.commit()

        token = generate_verification_token(str(profile.id))
        response = self.client.get(f'/verify-email/{token}')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Email Verified!", response.data)

        # Confirm DB state updated
        updated_profile = db.session.get(Profile, profile.id)
        self.assertTrue(updated_profile.is_verified)
        self.assertIsNotNone(updated_profile.verified_at)

    def test_verify_email_endpoint_invalid_token(self):
        """Test /verify-email/<token> with invalid token displays error."""
        response = self.client.get('/verify-email/invalid-token-123')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Verification Failed", response.data)

    @patch('app.services.mailer._send')
    def test_forgot_and_reset_password_flow(self, mock_send):
        """Test complete forgot password -> receive token -> reset password flow."""
        mock_send.return_value = True
        import uuid
        test_email = f"rosalind_{uuid.uuid4().hex[:6]}@lab.edu"

        from werkzeug.security import check_password_hash, generate_password_hash

        profile = Profile(
            full_name="Rosalind Franklin",
            email=test_email,
            password_hash=generate_password_hash("OldPassword123!"),
            is_verified=True,
        )
        db.session.add(profile)
        db.session.commit()

        # Step 1: Submit forgot password
        res = self.client.post('/forgot-password', data={'email': test_email})
        self.assertEqual(res.status_code, 302)  # redirects to login with flash

        # Step 2: Generate reset token & open reset page
        token = generate_reset_token(test_email)
        get_res = self.client.get(f'/reset-password?token={token}')
        self.assertEqual(get_res.status_code, 200)
        self.assertIn(b"Set new password", get_res.data)

        # Step 3: Submit new password
        post_res = self.client.post('/reset-password', data={
            'token': token,
            'password': 'NewSecurePassword456!',
            'confirm_password': 'NewSecurePassword456!',
        })
        self.assertEqual(post_res.status_code, 302)

        # Step 4: Verify new password in DB
        db.session.refresh(profile)
        self.assertTrue(check_password_hash(profile.password_hash, 'NewSecurePassword456!'))


if __name__ == '__main__':
    unittest.main()
