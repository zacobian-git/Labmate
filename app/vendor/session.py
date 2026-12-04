"""Separate session cookies for the vendor portal and the lab app.

Requests under /vendor use the cookie ``labcore_vendor`` (path /vendor, own
signing salt); every other request uses the normal lab session cookie. A lab
session can therefore never authenticate a vendor route, a vendor session can
never authenticate a lab route, and one browser can hold both at once.
CSRF tokens live in the session, so they are separated too.
"""
from flask import has_request_context, request
from flask.sessions import SecureCookieSessionInterface

VENDOR_PREFIX = '/vendor'
VENDOR_COOKIE = 'labcore_vendor'


def is_vendor_path(path: str) -> bool:
    return path == VENDOR_PREFIX or path.startswith(VENDOR_PREFIX + '/')


def _vendor_request() -> bool:
    return has_request_context() and is_vendor_path(request.path)


class SplitSessionInterface(SecureCookieSessionInterface):
    @property
    def salt(self):
        return 'labcore-vendor-session' if _vendor_request() else 'cookie-session'

    def get_cookie_name(self, app):
        return VENDOR_COOKIE if _vendor_request() else super().get_cookie_name(app)

    def get_cookie_path(self, app):
        return VENDOR_PREFIX if _vendor_request() else super().get_cookie_path(app)
