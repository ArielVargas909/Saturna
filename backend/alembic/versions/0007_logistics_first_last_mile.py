"""add additive logistics tables (first-mile pickup, last-mile delivery, couriers, partners, commissions)

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

MONEY = sa.Numeric(10, 2)


def upgrade() -> None:
    op.create_table(
        "sellers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("address", sa.String(240), nullable=False, server_default=""),
        sa.Column("zone", sa.String(80), nullable=False, server_default="Centro"),
        sa.Column("seller_type", sa.String(30), nullable=False, server_default="domicilio_particular"),
        sa.Column("trusted_center_name", sa.String(140), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_sellers_tenant_id", "sellers", ["tenant_id"])
    op.create_index("ix_sellers_phone", "sellers", ["phone"], unique=True)

    op.create_table(
        "couriers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("vehicle_type", sa.String(16), nullable=False, server_default="moto"),
        sa.Column("zones", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False, server_default="pendiente_verificacion"),
        sa.Column("accepted_liability", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("avg_rating", sa.Float(), nullable=False, server_default="5.0"),
        sa.Column("rating_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("blocked_until", sa.DateTime(), nullable=True),
        sa.Column("approved_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("notes", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_couriers_phone", "couriers", ["phone"], unique=True)
    op.create_index("ix_couriers_status", "couriers", ["status"])
    op.create_index("ix_couriers_blocked_until", "couriers", ["blocked_until"])

    op.create_table(
        "courier_documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("courier_id", sa.Integer(), sa.ForeignKey("couriers.id"), nullable=False),
        sa.Column("doc_type", sa.String(24), nullable=False),
        sa.Column("media_ref", sa.String(300), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_courier_documents_courier_id", "courier_documents", ["courier_id"])

    op.create_table(
        "partner_package_centers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("name", sa.String(140), nullable=False),
        sa.Column("zone", sa.String(80), nullable=False),
        sa.Column("address", sa.String(240), nullable=False, server_default=""),
        sa.Column("opening_hours", sa.String(140), nullable=False, server_default="Lun-Sáb 09:00 a 19:00"),
        sa.Column("phone", sa.String(30), nullable=False, server_default=""),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("notes", sa.String(240), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_partner_package_centers_tenant_id", "partner_package_centers", ["tenant_id"])
    op.create_index("ix_partner_package_centers_name", "partner_package_centers", ["name"], unique=True)
    op.create_index("ix_partner_package_centers_zone", "partner_package_centers", ["zone"])
    op.create_index("ix_partner_package_centers_active", "partner_package_centers", ["active"])

    op.create_table(
        "partner_prices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("center_id", sa.Integer(), sa.ForeignKey("partner_package_centers.id"), nullable=False),
        sa.Column("weight_tier", sa.String(20), nullable=False),
        sa.Column("min_price_bs", MONEY, nullable=False),
        sa.Column("max_price_bs", MONEY, nullable=False),
        sa.UniqueConstraint("center_id", "weight_tier", name="uq_partner_price_tier"),
    )
    op.create_index("ix_partner_prices_center_id", "partner_prices", ["center_id"])

    op.create_table(
        "pickup_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("seller_id", sa.Integer(), sa.ForeignKey("sellers.id"), nullable=True),
        sa.Column("seller_phone", sa.String(20), nullable=False),
        sa.Column("seller_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("seller_type", sa.String(30), nullable=False, server_default="domicilio_particular"),
        sa.Column("pickup_address", sa.String(240), nullable=False, server_default=""),
        sa.Column("pickup_zone", sa.String(80), nullable=False, server_default="Centro"),
        sa.Column("extra_km", sa.Float(), nullable=False, server_default="0"),
        sa.Column("weight_kg", sa.Float(), nullable=False, server_default="1"),
        sa.Column("oversized", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("num_items", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("restricted_window", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("time_window", sa.String(120), nullable=False, server_default=""),
        sa.Column("partner_center_id", sa.Integer(), sa.ForeignKey("partner_package_centers.id"), nullable=True),
        sa.Column("destination_center_name", sa.String(140), nullable=False, server_default=""),
        sa.Column("package_description", sa.String(240), nullable=False, server_default=""),
        sa.Column("base_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("distance_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("weight_volume_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("batch_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("window_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("courier_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("center_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("optional_delivery_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("platform_commission_bs", MONEY, nullable=False, server_default="3.00"),
        sa.Column("total_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("status", sa.String(30), nullable=False, server_default="confirmado"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_pickup_requests_code", "pickup_requests", ["code"], unique=True)
    op.create_index("ix_pickup_requests_tenant_id", "pickup_requests", ["tenant_id"])
    op.create_index("ix_pickup_requests_seller_id", "pickup_requests", ["seller_id"])
    op.create_index("ix_pickup_requests_seller_phone", "pickup_requests", ["seller_phone"])
    op.create_index("ix_pickup_requests_status", "pickup_requests", ["status"])

    op.create_table(
        "pickups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("request_id", sa.Integer(), sa.ForeignKey("pickup_requests.id"), nullable=False),
        sa.Column("courier_id", sa.Integer(), sa.ForeignKey("couriers.id"), nullable=True),
        sa.Column("status", sa.String(36), nullable=False, server_default="pendiente_asignacion"),
        sa.Column("assigned_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("assigned_at", sa.DateTime(), nullable=True),
        sa.Column("picked_up_at", sa.DateTime(), nullable=True),
        sa.Column("delivered_to_center_at", sa.DateTime(), nullable=True),
        sa.Column("notes", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_pickups_request_id", "pickups", ["request_id"], unique=True)
    op.create_index("ix_pickups_courier_id", "pickups", ["courier_id"])
    op.create_index("ix_pickups_status", "pickups", ["status"])

    op.create_table(
        "delivery_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id"), nullable=True),
        sa.Column("buyer_phone", sa.String(20), nullable=False),
        sa.Column("buyer_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("delivery_address", sa.String(240), nullable=False, server_default=""),
        sa.Column("delivery_zone", sa.String(80), nullable=False, server_default="Centro"),
        sa.Column("vehicle_type", sa.String(16), nullable=False, server_default="moto"),
        sa.Column("extra_km", sa.Float(), nullable=False, server_default="0"),
        sa.Column("is_night", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("base_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("distance_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("night_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("courier_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("center_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("platform_commission_bs", MONEY, nullable=False, server_default="3.00"),
        sa.Column("total_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("status", sa.String(30), nullable=False, server_default="confirmado"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_delivery_requests_code", "delivery_requests", ["code"], unique=True)
    op.create_index("ix_delivery_requests_tenant_id", "delivery_requests", ["tenant_id"])
    op.create_index("ix_delivery_requests_package_id", "delivery_requests", ["package_id"])
    op.create_index("ix_delivery_requests_buyer_phone", "delivery_requests", ["buyer_phone"])
    op.create_index("ix_delivery_requests_status", "delivery_requests", ["status"])

    op.create_table(
        "deliveries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("request_id", sa.Integer(), sa.ForeignKey("delivery_requests.id"), nullable=False),
        sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id"), nullable=True),
        sa.Column("courier_id", sa.Integer(), sa.ForeignKey("couriers.id"), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="pendiente_asignacion"),
        sa.Column("assigned_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("assigned_at", sa.DateTime(), nullable=True),
        sa.Column("picked_from_center_at", sa.DateTime(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(), nullable=True),
        sa.Column("qr_token_id", sa.Integer(), sa.ForeignKey("qr_tokens.id"), nullable=True),
        sa.Column("qr_validated_at", sa.DateTime(), nullable=True),
        sa.Column("qr_validated_by_phone", sa.String(20), nullable=True),
        sa.Column("validation_method", sa.String(24), nullable=False, server_default=""),
        sa.Column("notes", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_deliveries_request_id", "deliveries", ["request_id"], unique=True)
    op.create_index("ix_deliveries_package_id", "deliveries", ["package_id"])
    op.create_index("ix_deliveries_courier_id", "deliveries", ["courier_id"])
    op.create_index("ix_deliveries_status", "deliveries", ["status"])

    op.create_table(
        "transfer_evidence",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_kind", sa.String(16), nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("courier_id", sa.Integer(), sa.ForeignKey("couriers.id"), nullable=False),
        sa.Column("stage", sa.String(36), nullable=False),
        sa.Column("media_ref", sa.String(300), nullable=False),
        sa.Column("caption", sa.String(240), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_transfer_evidence_order_kind", "transfer_evidence", ["order_kind"])
    op.create_index("ix_transfer_evidence_order_id", "transfer_evidence", ["order_id"])
    op.create_index("ix_transfer_evidence_courier_id", "transfer_evidence", ["courier_id"])

    op.create_table(
        "courier_ratings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("courier_id", sa.Integer(), sa.ForeignKey("couriers.id"), nullable=False),
        sa.Column("order_kind", sa.String(16), nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("rater_phone", sa.String(20), nullable=False),
        sa.Column("stars", sa.Integer(), nullable=False),
        sa.Column("comment", sa.String(240), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_courier_ratings_courier_id", "courier_ratings", ["courier_id"])

    op.create_table(
        "platform_commissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("order_kind", sa.String(20), nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=True),
        sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id"), nullable=True),
        sa.Column("order_code", sa.String(24), nullable=False, server_default=""),
        sa.Column("commission_bs", MONEY, nullable=False),
        sa.Column("courier_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("center_fee_bs", MONEY, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_platform_commissions_tenant_id", "platform_commissions", ["tenant_id"])
    op.create_index("ix_platform_commissions_order_kind", "platform_commissions", ["order_kind"])
    op.create_index("ix_platform_commissions_order_id", "platform_commissions", ["order_id"])
    op.create_index("ix_platform_commissions_package_id", "platform_commissions", ["package_id"])
    op.create_index("ix_platform_commissions_created_at", "platform_commissions", ["created_at"])

    op.create_table(
        "pin_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("delivery_id", sa.Integer(), sa.ForeignKey("deliveries.id"), nullable=False),
        sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id"), nullable=True),
        sa.Column("pin_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("used_by_phone", sa.String(20), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_pin_tokens_delivery_id", "pin_tokens", ["delivery_id"])
    op.create_index("ix_pin_tokens_package_id", "pin_tokens", ["package_id"])
    op.create_index("ix_pin_tokens_pin_hash", "pin_tokens", ["pin_hash"])

    op.create_table(
        "logistics_incidents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("order_kind", sa.String(20), nullable=False, server_default="delivery"),
        sa.Column("order_id", sa.Integer(), nullable=True),
        sa.Column("courier_id", sa.Integer(), sa.ForeignKey("couriers.id"), nullable=True),
        sa.Column("incident_type", sa.String(36), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        sa.Column("reported_by_phone", sa.String(20), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="abierto"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_logistics_incidents_tenant_id", "logistics_incidents", ["tenant_id"])
    op.create_index("ix_logistics_incidents_courier_id", "logistics_incidents", ["courier_id"])
    op.create_index("ix_logistics_incidents_incident_type", "logistics_incidents", ["incident_type"])
    op.create_index("ix_logistics_incidents_status", "logistics_incidents", ["status"])
    op.create_index("ix_logistics_incidents_created_at", "logistics_incidents", ["created_at"])


def downgrade() -> None:
    for tbl in (
        "logistics_incidents",
        "pin_tokens",
        "platform_commissions",
        "courier_ratings",
        "transfer_evidence",
        "deliveries",
        "delivery_requests",
        "pickups",
        "pickup_requests",
        "partner_prices",
        "partner_package_centers",
        "courier_documents",
        "couriers",
        "sellers",
    ):
        op.drop_table(tbl)
