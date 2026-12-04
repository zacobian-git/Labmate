"""Write migrations/supabase_schema.sql: every table, column and index of the app, for Supabase.

The file is generated from the SQLAlchemy models, so it always matches the code:

    python scripts/export_supabase_schema.py

The SQL is idempotent. On an empty database it creates everything; on an existing
one it only adds what is missing (tables, columns, indexes, named constraints) and
never drops or changes data.
"""
from __future__ import annotations

import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import CheckConstraint, UniqueConstraint  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402
from sqlalchemy.schema import CreateIndex, CreateTable  # noqa: E402
from sqlalchemy.sql.elements import ClauseElement  # noqa: E402

from app.extensions import db  # noqa: E402
import app.models  # noqa: E402,F401
from app import _PERFORMANCE_INDEXES  # noqa: E402

DIALECT = postgresql.dialect()
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'migrations', 'supabase_schema.sql')

# Partial unique indexes the app creates at startup (app/__init__.py), not declared on models.
STARTUP_INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_suppliers_portal_user ON suppliers (portal_user_id) '
    'WHERE portal_user_id IS NOT NULL',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_suppliers_org_vendor ON suppliers (organization_id, vendor_id) '
    'WHERE vendor_id IS NOT NULL',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_plans_razorpay_plan_id ON plans (razorpay_plan_id) '
    'WHERE razorpay_plan_id IS NOT NULL',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_subscription_gateway_id ON subscription (subscription_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_gateway_id ON payments (payment_id)',
)


def _clean(sql: str) -> str:
    lines = [line.rstrip().replace('\t', '    ') for line in sql.strip().splitlines()]
    return '\n'.join(line for line in lines if line.strip())


def _default(col) -> str | None:
    sd = col.server_default
    if sd is None or not hasattr(sd, 'arg'):
        return None
    arg = sd.arg
    if isinstance(arg, ClauseElement):
        return str(arg.compile(dialect=DIALECT))
    return "'" + str(arg).replace("'", "''") + "'"


def _add_column(table, col) -> str:
    """ALTER … ADD COLUMN IF NOT EXISTS, safe on a table that already has rows."""
    parts = [f'ALTER TABLE {table.name} ADD COLUMN IF NOT EXISTS {col.name} {col.type.compile(dialect=DIALECT)}']
    default = _default(col)
    if default:
        parts.append(f'DEFAULT {default}')
        if not col.nullable:
            parts.append('NOT NULL')          # without a default, NOT NULL would fail on existing rows
    fks = list(col.foreign_keys)
    if len(fks) == 1:
        fk = fks[0]
        ref = f'REFERENCES {fk.column.table.name} ({fk.column.name})'
        if fk.ondelete:
            ref += f' ON DELETE {fk.ondelete}'
        parts.append(ref)
    return ' '.join(parts) + ';'


def _named_constraints(table) -> list[str]:
    out = []
    for c in table.constraints:
        if not c.name or not isinstance(c, (CheckConstraint, UniqueConstraint)):
            continue
        if isinstance(c, CheckConstraint):
            body = f'CHECK ({c.sqltext})'
        else:
            body = 'UNIQUE (' + ', '.join(col.name for col in c.columns) + ')'
        out.append(f'DO $$ BEGIN\n    ALTER TABLE {table.name} ADD CONSTRAINT {c.name} {body};\n'
                   'EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;\nEND $$;')
    return out


def build() -> str:
    tables = db.metadata.sorted_tables
    out = [f"""-- LABCORE: complete database schema for Supabase (PostgreSQL).
-- Generated from the SQLAlchemy models by scripts/export_supabase_schema.py on {date.today().isoformat()}.
-- Do not edit by hand: change the models and run the script again.
--
-- {len(tables)} tables. Safe to run more than once, on an empty or an existing database:
--   * missing tables are created (CREATE TABLE IF NOT EXISTS);
--   * missing columns are added to existing tables (ADD COLUMN IF NOT EXISTS);
--   * missing indexes and named constraints are added;
--   * nothing is dropped, renamed or rewritten.
--
-- How to run: Supabase dashboard -> SQL Editor -> paste this file -> Run.
-- Or:  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/supabase_schema.sql
--
-- Row Level Security is enabled on every table with no policies. The app connects
-- with the database owner (DATABASE_URL), which is not affected, while the public
-- Supabase REST API (anon / authenticated keys) can no longer read or write the data.
--
-- After it, seed data with:
--   flask billing seed-plans && flask billing sync-plans
--   flask vendors seed-categories

BEGIN;
"""]
    for table in tables:
        out.append(f'-- ── {table.name} ' + '─' * max(4, 70 - len(table.name)))
        create = _clean(str(CreateTable(table).compile(dialect=DIALECT)))
        out.append(create.replace('CREATE TABLE ', 'CREATE TABLE IF NOT EXISTS ', 1) + ';')
        pk = {c.name for c in table.primary_key.columns}
        out.extend(_add_column(table, c) for c in table.columns if c.name not in pk)
        pk_cols = list(table.primary_key.columns)
        if len(pk_cols) == 1 and isinstance(pk_cols[0].type, postgresql.UUID):
            # The app supplies ids itself; a database default also allows inserts from the SQL editor.
            out.append(f'ALTER TABLE {table.name} ALTER COLUMN {pk_cols[0].name} SET DEFAULT gen_random_uuid();')
        out.extend(_named_constraints(table))
        out.append('')

    out.append('-- ── Indexes ' + '─' * 64)
    seen = set()
    for table in tables:
        for ix in sorted(table.indexes, key=lambda i: i.name or ''):
            sql = _clean(str(CreateIndex(ix).compile(dialect=DIALECT)))
            sql = sql.replace('CREATE UNIQUE INDEX ', 'CREATE UNIQUE INDEX IF NOT EXISTS ', 1) \
                     .replace('CREATE INDEX ', 'CREATE INDEX IF NOT EXISTS ', 1)
            seen.add(ix.name)
            out.append(sql + ';')
    for sql in STARTUP_INDEXES + tuple(_PERFORMANCE_INDEXES):
        name = sql.split(' IF NOT EXISTS ', 1)[1].split(' ', 1)[0]
        if name not in seen:
            seen.add(name)
            out.append(sql + ';')
    out.append('')

    out.append('-- ── Row Level Security (blocks the public REST API; the app is unaffected) ──')
    out.extend(f'ALTER TABLE {t.name} ENABLE ROW LEVEL SECURITY;' for t in tables)
    out.append('\nCOMMIT;\n')
    return '\n'.join(out)


if __name__ == '__main__':
    sql = build()
    with open(OUT, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(sql)
    print(f'Wrote {OUT} ({len(db.metadata.sorted_tables)} tables)')
