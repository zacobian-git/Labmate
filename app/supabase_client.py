"""
app/supabase_client.py — Supabase client singleton for LabMate.

Provides two clients:
  1. `supabase` — service-role client for server-side operations (bypasses RLS)
  2. `get_user_client(jwt)` — creates a per-request client authenticated
     with the user's JWT so that RLS policies are enforced

Usage:
    from app.supabase_client import supabase, get_user_client
"""
import os
from supabase import create_client, Client


def _get_url() -> str:
    url = os.environ.get('SUPABASE_URL', '').strip()
    if not url:
        raise RuntimeError('SUPABASE_URL environment variable is not set')
    return url


def _get_service_key() -> str:
    key = os.environ.get('SUPABASE_SERVICE_ROLE_KEY', '').strip()
    if not key:
        raise RuntimeError('SUPABASE_SERVICE_ROLE_KEY environment variable is not set')
    return key


def _get_anon_key() -> str:
    key = os.environ.get('SUPABASE_ANON_KEY', '').strip()
    if not key:
        raise RuntimeError('SUPABASE_ANON_KEY environment variable is not set')
    return key


# ── Service-role client (server-side, bypasses RLS) ──────────────────────────
_supabase: Client | None = None


def get_supabase() -> Client:
    """Lazily initialise and return the service-role Supabase client."""
    global _supabase
    if _supabase is None:
        _supabase = create_client(_get_url(), _get_service_key())
    return _supabase


# Convenience alias — import as `from app.supabase_client import supabase`
# Will be initialised on first access
class _SupabaseLazy:
    """Lazy proxy so the client is only created when first used."""
    def __getattr__(self, name):
        return getattr(get_supabase(), name)

supabase = _SupabaseLazy()


# ── Per-user client (RLS-aware) ──────────────────────────────────────────────

def get_user_client(access_token: str) -> Client:
    """
    Create a Supabase client authenticated with the user's JWT.
    RLS policies will be enforced based on the token's `sub` (auth.uid()).
    Raises RuntimeError if the client cannot be created.
    """
    try:
        client = create_client(_get_url(), _get_anon_key())
        client.auth.set_session(access_token, '')
        return client
    except Exception as e:
        raise RuntimeError(f'Failed to create user client: {e}') from e

