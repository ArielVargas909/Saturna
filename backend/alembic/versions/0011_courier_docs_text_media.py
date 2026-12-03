"""widen courier_documents.media_ref to TEXT to store compressed photo uploads (CI front/back, REJAP, vehicle)

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("courier_documents") as batch_op:
        batch_op.alter_column(
            "media_ref",
            existing_type=sa.String(300),
            type_=sa.Text(),
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("courier_documents") as batch_op:
        batch_op.alter_column(
            "media_ref",
            existing_type=sa.Text(),
            type_=sa.String(300),
            existing_nullable=False,
        )
