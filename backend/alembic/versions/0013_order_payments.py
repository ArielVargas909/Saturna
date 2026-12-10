"""cobros registrados por el repartidor (efectivo o QR) al recoger del vendedor o entregar al cliente

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "order_payments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("pickup_id", sa.Integer(), sa.ForeignKey("pickups.id"), nullable=False, index=True),
        sa.Column("order_code", sa.String(20), nullable=False, server_default=""),
        sa.Column("payer", sa.String(16), nullable=False),
        sa.Column("payer_phone", sa.String(20), nullable=False, server_default=""),
        sa.Column("method", sa.String(16), nullable=False),
        sa.Column("amount_bs", sa.Numeric(10, 2), nullable=False),
        sa.Column("courier_id", sa.Integer(), sa.ForeignKey("couriers.id"), nullable=True, index=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("pickup_id", "payer", name="uq_order_payments_pickup_payer"),
    )


def downgrade() -> None:
    op.drop_table("order_payments")
