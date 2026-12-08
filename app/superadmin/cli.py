"""``flask create-superadmin <email>``: the only way to create a super admin.

    flask create-superadmin owner@example.com            # new account; password prompted
    flask create-superadmin owner@example.com --promote  # existing account with no organisation
"""
from __future__ import annotations

import click

from app.superadmin.services import SuperAdminError, create_super_admin


@click.command('create-superadmin')
@click.argument('email')
@click.option('--promote', is_flag=True, help='Make an existing account (with no organisation) a super admin.')
@click.password_option('--password', prompt='Password (at least 12 characters)',
                       help='Prompted when omitted; avoid passing it on the command line.')
def create_superadmin_command(email: str, promote: bool, password: str) -> None:
    """Create a platform super admin (not tied to any organisation)."""
    try:
        profile = create_super_admin(email, password, promote=promote)
    except SuperAdminError as e:
        raise click.ClickException(e.message) from e
    click.echo(f'Super admin ready: {profile.email}. Sign in at /login, then open /superadmin.')
    click.echo('Turn on two-factor sign-in from the console: Security.')
