"""Operator commands: ``flask vendors <command>``.

    seed-categories              insert the default marketplace categories that are missing
    sweep                        renewal reminders, lapse notices, request expiry (run daily)
    migrate-portal-accounts      move invitation-portal suppliers to vendor accounts (once)
"""
from __future__ import annotations

import click
from flask.cli import AppGroup

from app.extensions import db
from app.models import VendorCategory

vendors_cli = AppGroup('vendors', help='Vendor portal and marketplace maintenance.')

DEFAULT_CATEGORIES = (
    'Antibodies', 'Cell culture', 'Chemicals', 'Consumables & plasticware', 'Enzymes & kits',
    'Glassware', 'Lab equipment', 'Lab furniture', 'Molecular biology', 'Reagents',
    'Safety & PPE', 'Service & calibration', 'Software', 'Standards & reference materials',
)


def seed_categories() -> int:
    from app.vendor.validation import slugify
    added = 0
    for name in DEFAULT_CATEGORIES:
        slug = slugify(name)
        if not VendorCategory.query.filter_by(slug=slug).first():
            db.session.add(VendorCategory(slug=slug, name=name))
            added += 1
    db.session.commit()
    return added


@vendors_cli.command('seed-categories')
def seed_categories_cmd():
    click.echo(f'Inserted {seed_categories()} categor(y/ies).')


@vendors_cli.command('sweep')
def sweep_cmd():
    """Daily: renewal reminders, lapse notices, expired requests, legacy deadline."""
    from app.vendor.billing import sweep
    counts = sweep()
    click.echo(', '.join(f'{k}={v}' for k, v in counts.items()))


@vendors_cli.command('migrate-portal-accounts')
@click.option('--dry-run', is_flag=True, help='Report what would change without saving.')
def migrate_cmd(dry_run):
    from app.vendor.migrate import migrate_portal_accounts
    stats = migrate_portal_accounts(dry_run=dry_run)
    click.echo(('DRY RUN: ' if dry_run else '') + ', '.join(f'{k}={v}' for k, v in stats.items()))
