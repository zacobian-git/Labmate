"""Predefined categories and storage locations for a new organisation.

Every plan gets these, so a free lab (which cannot create its own until Basic)
can file items from day one. ``seed_org_defaults`` only fills an empty list:
it never renames, duplicates or brings back something an organisation removed.
"""
from __future__ import annotations

from app.extensions import db

DEFAULT_CATEGORIES: tuple[tuple[str, str], ...] = (
    ('Chemicals & Reagents', 'Laboratory chemicals, salts and reagents'),
    ('Solvents', 'Organic and inorganic solvents'),
    ('Buffers & Media', 'Buffers, culture media and supplements'),
    ('Biologicals', 'Antibodies, enzymes, cell lines and other biological materials'),
    ('Kits & Assays', 'Commercial kits and assay reagents'),
    ('Standards & Reference Materials', 'Calibration standards and certified reference materials'),
    ('Glassware', 'Beakers, flasks, cylinders and other glassware'),
    ('Plasticware & Consumables', 'Tips, tubes, plates, gloves and other consumables'),
    ('Instruments & Equipment', 'Small instruments, spares and accessories'),
    ('Safety & PPE', 'Protective equipment, spill kits and safety supplies'),
    ('Gases', 'Gas cylinders and cryogens'),
    ('Cleaning & Sterilisation', 'Detergents, disinfectants and autoclave supplies'),
)

# (name, type, parent name or None). Parents come before their children.
DEFAULT_LOCATIONS: tuple[tuple[str, str, str | None], ...] = (
    ('Main Lab', 'room', None),
    ('Bench Shelf A', 'shelf', 'Main Lab'),
    ('Bench Shelf B', 'shelf', 'Main Lab'),
    ('Cold Room', 'room', None),
    ('Refrigerator (2–8 °C)', 'fridge', 'Cold Room'),
    ('Freezer (−20 °C)', 'freezer', 'Cold Room'),
    ('Ultra-low Freezer (−80 °C)', 'freezer', 'Cold Room'),
    ('Chemical Store', 'room', None),
    ('Flammables Cabinet', 'cabinet', 'Chemical Store'),
    ('Acids & Corrosives Cabinet', 'cabinet', 'Chemical Store'),
    ('General Store Room', 'room', None),
)


def seed_org_defaults(org_id, commit: bool = True) -> dict[str, int]:
    """Add the predefined categories and locations an organisation does not have yet.

    Categories are added only if the organisation has none, and locations only
    if it has none, so a list someone has already shaped is left alone.
    """
    from app.models import Category, Location

    added = {'categories': 0, 'locations': 0}
    if not Category.for_org(org_id).first():
        for name, description in DEFAULT_CATEGORIES:
            db.session.add(Category(organization_id=org_id, name=name, description=description))
            added['categories'] += 1
    if not Location.for_org(org_id).first():
        made: dict[str, Location] = {}
        for name, kind, parent_name in DEFAULT_LOCATIONS:
            parent = made.get(parent_name) if parent_name else None
            loc = Location(organization_id=org_id, name=name, type=kind, is_active=True,
                           parent=parent, path=f'{parent.path} > {name}' if parent else name)
            db.session.add(loc)
            made[name] = loc
            added['locations'] += 1
    if any(added.values()):
        db.session.flush()
        if commit:
            db.session.commit()
    return added


def seed_if_brand_new(org_id) -> None:
    """Seed an organisation that has no categories, locations or items at all.

    Covers organisations created before defaults existed, the first time
    someone opens a screen that needs them. Never raises into the page.
    """
    from flask import current_app
    from app.models import Category, InventoryItem, Location
    try:
        if (Category.for_org(org_id).first() or Location.for_org(org_id).first()
                or InventoryItem.for_org(org_id).first()):
            return
        seed_org_defaults(org_id)
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Could not add default categories and locations for %s', org_id)


def _seed_command():
    import click
    from flask.cli import with_appcontext

    @click.command('seed-org-defaults')
    @with_appcontext
    def seed_org_defaults_command():
        """Give every organisation with no categories / no locations the predefined ones."""
        from app.models import Organization
        totals = {'organisations': 0, 'categories': 0, 'locations': 0}
        for org in Organization.query.filter(Organization.deleted_at.is_(None)).all():
            added = seed_org_defaults(org.id)
            if any(added.values()):
                totals['organisations'] += 1
                totals['categories'] += added['categories']
                totals['locations'] += added['locations']
        click.echo(f"Seeded {totals['organisations']} organisation(s): "
                   f"{totals['categories']} categories, {totals['locations']} locations.")
    return seed_org_defaults_command


seed_org_defaults_command = _seed_command()
