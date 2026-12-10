"""QR de entrega en mano (paquetería/vendedor/cliente generan, repartidor escanea), ubicación GPS y envío inmediato

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("intake_qr_tokens") as batch_op:
        batch_op.alter_column("pickup_id", existing_type=sa.Integer(), nullable=True)
        batch_op.add_column(sa.Column("purpose", sa.String(16), nullable=False, server_default="ingreso"))
        batch_op.add_column(sa.Column("issued_by_tenant_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("issued_by_user_id", sa.Integer(), nullable=True))
    with op.batch_alter_table("pickup_requests") as batch_op:
        batch_op.add_column(sa.Column("service_mode", sa.String(16), nullable=False, server_default="paqueteria"))
        batch_op.add_column(sa.Column("pickup_lat", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("pickup_lng", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("dest_lat", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("dest_lng", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("delivery_fee_bs", sa.Numeric(10, 2), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("buyer_confirmed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("pickup_requests") as batch_op:
        for col in ("buyer_confirmed_at", "delivery_fee_bs", "dest_lng", "dest_lat", "pickup_lng", "pickup_lat", "service_mode"):
            batch_op.drop_column(col)
    with op.batch_alter_table("intake_qr_tokens") as batch_op:
        batch_op.drop_column("issued_by_user_id")
        batch_op.drop_column("issued_by_tenant_id")
        batch_op.drop_column("purpose")
        batch_op.alter_column("pickup_id", existing_type=sa.Integer(), nullable=False)
