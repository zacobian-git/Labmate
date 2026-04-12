"""add_po_status_to_new_item_request

Revision ID: c69bfceddceb
Revises: 8f01a8d9318c
Create Date: 2026-04-13 01:41:28.836285

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c69bfceddceb'
down_revision = '8f01a8d9318c'
branch_labels = None
depends_on = None


def upgrade():
    # Add po_status column to new_item_request table
    op.add_column('new_item_request', sa.Column('po_status', sa.String(length=20), nullable=True))


def downgrade():
    # Remove po_status column from new_item_request table
    op.drop_column('new_item_request', 'po_status')
