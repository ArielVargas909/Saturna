"""cobro prepago con créditos del vendedor, toma de pedidos por el repartidor, pedidos con fecha y hora,
límite de intentos de OTP y PIN

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "seller_credit_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("seller_id", sa.Integer(), sa.ForeignKey("sellers.id"), nullable=False, index=True),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("amount_bs", sa.Numeric(10, 2), nullable=False, server_default="0"),
        sa.Column("reason", sa.String(20), nullable=False),
        sa.Column("order_code", sa.String(24), nullable=False, server_default=""),
        sa.Column("note", sa.String(200), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False, index=True),
    )
    with op.batch_alter_table("pickup_requests") as b:
        b.add_column(sa.Column("scheduled_at", sa.DateTime(), nullable=True))
        b.add_column(sa.Column("service_credits", sa.Integer(), nullable=False, server_default="0"))
        b.create_index("ix_pickup_requests_scheduled_at", ["scheduled_at"])
    with op.batch_alter_table("delivery_requests") as b:
        b.add_column(sa.Column("scheduled_at", sa.DateTime(), nullable=True))
        b.create_index("ix_delivery_requests_scheduled_at", ["scheduled_at"])
    with op.batch_alter_table("pickups") as b:
        b.add_column(sa.Column("claimed_via", sa.String(16), nullable=False, server_default=""))
    with op.batch_alter_table("deliveries") as b:
        b.add_column(sa.Column("claimed_via", sa.String(16), nullable=False, server_default=""))
    with op.batch_alter_table("pin_tokens") as b:
        b.add_column(sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"))
    with op.batch_alter_table("courier_access_codes") as b:
        b.add_column(sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("courier_access_codes") as b:
        b.drop_column("failed_attempts")
    with op.batch_alter_table("pin_tokens") as b:
        b.drop_column("failed_attempts")
    with op.batch_alter_table("deliveries") as b:
        b.drop_column("claimed_via")
    with op.batch_alter_table("pickups") as b:
        b.drop_column("claimed_via")
    with op.batch_alter_table("delivery_requests") as b:
        b.drop_index("ix_delivery_requests_scheduled_at")
        b.drop_column("scheduled_at")
    with op.batch_alter_table("pickup_requests") as b:
        b.drop_index("ix_pickup_requests_scheduled_at")
        b.drop_column("service_credits")
        b.drop_column("scheduled_at")
    op.drop_table("seller_credit_entries")
