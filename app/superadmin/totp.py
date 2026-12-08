"""Optional TOTP (RFC 6238) second factor for super admin accounts.

``pyotp`` is imported only when 2FA is used, so a missing package never stops
the app (or ``flask create-superadmin``) from starting.
"""
from __future__ import annotations

import base64
import io

ISSUER = 'LABCORE Platform'


def _pyotp():
    import pyotp
    return pyotp


def new_secret() -> str:
    return _pyotp().random_base32()


def verify(secret: str | None, code: str | None) -> bool:
    """Accept the current code or one 30-second step either side (clock drift)."""
    code = ''.join(ch for ch in (code or '') if ch.isdigit())
    if not secret or len(code) != 6:
        return False
    return _pyotp().TOTP(secret).verify(code, valid_window=1)


def provisioning_uri(secret: str, email: str) -> str:
    return _pyotp().TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER)


def qr_data_uri(uri: str) -> str | None:
    """An inline SVG QR code for the authenticator app, or None if unavailable."""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    buf = io.BytesIO()
    qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=8).save(buf)
    return 'data:image/svg+xml;base64,' + base64.b64encode(buf.getvalue()).decode()
