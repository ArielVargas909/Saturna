"""liquidación con repartidores: comisión por cobro y pagos de deuda registrados por el superadmin

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("order_payments") as batch_op:
        batch_op.add_column(sa.Column("commission_bs", sa.Numeric(10, 2), nullable=False, server_default="0"))
    op.create_table(
        "courier_settlements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("courier_id", sa.Integer(), sa.ForeignKey("couriers.id"), nullable=False, index=True),
        sa.Column("amount_bs", sa.Numeric(10, 2), nullable=False),
        sa.Column("method", sa.String(16), nullable=False, server_default="qr"),
        sa.Column("note", sa.String(200), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("courier_settlements")
    with op.batch_alter_table("order_payments") as batch_op:
        batch_op.drop_column("commission_bs")
