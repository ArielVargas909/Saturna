"""add pickup_items table for multi-recipient pickups in a single batch

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

MONEY = sa.Numeric(10, 2)


def upgrade() -> None:
    op.create_table(
        "pickup_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("request_id", sa.Integer(), sa.ForeignKey("pickup_requests.id"), nullable=False),
        sa.Column("buyer_id", sa.Integer(), sa.ForeignKey("buyers.id"), nullable=True),
        sa.Column("buyer_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("buyer_phone", sa.String(20), nullable=False, server_default=""),
        sa.Column("buyer_zone", sa.String(80), nullable=False, server_default=""),
        sa.Column("buyer_address", sa.String(240), nullable=False, server_default=""),
        sa.Column("declared_content", sa.String(300), nullable=False, server_default=""),
        sa.Column("weight_kg", sa.Float(), nullable=False, server_default="1"),
        sa.Column("cod_on_delivery", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cod_amount_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_pickup_items_request_id", "pickup_items", ["request_id"])
    op.create_index("ix_pickup_items_buyer_id", "pickup_items", ["buyer_id"])
    op.create_index("ix_pickup_items_buyer_phone", "pickup_items", ["buyer_phone"])
    op.create_index("ix_pickup_items_package_id", "pickup_items", ["package_id"])


def downgrade() -> None:
    op.drop_table("pickup_items")
