import hashlib
import hmac

from flask import Flask

from app.billing.webhook import verify_signature


def test_razorpay_webhook_signature_uses_the_raw_body():
    app = Flask(__name__)
    app.config['RAZORPAY_WEBHOOK_SECRET'] = 'test-webhook-secret'
    raw_body = b'{"event":"subscription.activated"}'
    signature = hmac.new(b'test-webhook-secret', raw_body, hashlib.sha256).hexdigest()
    with app.app_context():
        assert verify_signature(raw_body, signature)
        assert not verify_signature(raw_body + b' ', signature)
        assert not verify_signature(raw_body, 'not-a-valid-signature')
