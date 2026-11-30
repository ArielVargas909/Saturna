"""add RBAC super_admins (2FA), buyers, intake_qr_tokens, qr_events, courier_access_codes and pickup buyer fields

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

MONEY = sa.Numeric(10, 2)


def upgrade() -> None:
    op.create_table(
        "super_admins",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(160), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("totp_secret", sa.String(64), nullable=False),
        sa.Column("totp_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_super_admins_email", "super_admins", ["email"], unique=True)

    op.create_table(
        "buyers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("zone", sa.String(80), nullable=False, server_default=""),
        sa.Column("address", sa.String(240), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_buyers_phone", "buyers", ["phone"], unique=True)

    op.create_table(
        "intake_qr_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("pickup_id", sa.Integer(), sa.ForeignKey("pickups.id"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("used_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_intake_qr_tokens_pickup_id", "intake_qr_tokens", ["pickup_id"])
    op.create_index("ix_intake_qr_tokens_token_hash", "intake_qr_tokens", ["token_hash"], unique=True)

    op.create_table(
        "qr_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_kind", sa.String(20), nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=True),
        sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id"), nullable=True),
        sa.Column("qr_type", sa.String(24), nullable=False),
        sa.Column("scanned_by_role", sa.String(24), nullable=False),
        sa.Column("scanned_by_id", sa.Integer(), nullable=True),
        sa.Column("scanned_by_phone", sa.String(20), nullable=False, server_default=""),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_qr_events_order_kind", "qr_events", ["order_kind"])
    op.create_index("ix_qr_events_order_id", "qr_events", ["order_id"])
    op.create_index("ix_qr_events_package_id", "qr_events", ["package_id"])
    op.create_index("ix_qr_events_qr_type", "qr_events", ["qr_type"])
    op.create_index("ix_qr_events_result", "qr_events", ["result"])
    op.create_index("ix_qr_events_created_at", "qr_events", ["created_at"])

    op.create_table(
        "courier_access_codes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("courier_id", sa.Integer(), sa.ForeignKey("couriers.id"), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_courier_access_codes_courier_id", "courier_access_codes", ["courier_id"])
    op.create_index("ix_courier_access_codes_code_hash", "courier_access_codes", ["code_hash"])

    # Columnas aditivas en tablas logísticas de 0007 (sin tocar tablas base de Saturna)
    with op.batch_alter_table("pickup_requests") as batch_op:
        batch_op.add_column(sa.Column("buyer_id", sa.Integer(), sa.ForeignKey("buyers.id"), nullable=True))
        batch_op.add_column(sa.Column("buyer_name", sa.String(120), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("buyer_phone", sa.String(20), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("buyer_zone", sa.String(80), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("buyer_address", sa.String(240), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("declared_content", sa.String(300), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("cod_on_delivery", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column("cod_amount_bs", MONEY, nullable=False, server_default="0"))
        batch_op.create_index("ix_pickup_requests_buyer_id", ["buyer_id"])
        batch_op.create_index("ix_pickup_requests_buyer_phone", ["buyer_phone"])

    with op.batch_alter_table("pickups") as batch_op:
        batch_op.add_column(sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id"), nullable=True))
        batch_op.add_column(sa.Column("intake_qr_validated_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("intake_qr_scanned_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True))
        batch_op.create_index("ix_pickups_package_id", ["package_id"])


def downgrade() -> None:
    with op.batch_alter_table("pickups") as batch_op:
        batch_op.drop_index("ix_pickups_package_id")
        batch_op.drop_column("intake_qr_scanned_by_user_id")
        batch_op.drop_column("intake_qr_validated_at")
        batch_op.drop_column("package_id")

    with op.batch_alter_table("pickup_requests") as batch_op:
        batch_op.drop_index("ix_pickup_requests_buyer_phone")
        batch_op.drop_index("ix_pickup_requests_buyer_id")
        batch_op.drop_column("cod_amount_bs")
        batch_op.drop_column("cod_on_delivery")
        batch_op.drop_column("declared_content")
        batch_op.drop_column("buyer_address")
        batch_op.drop_column("buyer_zone")
        batch_op.drop_column("buyer_phone")
        batch_op.drop_column("buyer_name")
        batch_op.drop_column("buyer_id")

    for tbl in (
        "courier_access_codes",
        "qr_events",
        "intake_qr_tokens",
        "buyers",
        "super_admins",
    ):
        op.drop_table(tbl)
