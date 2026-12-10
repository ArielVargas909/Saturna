"""Modelos aditivos para recojo a domicilio, entrega a domicilio, repartidores, aliadas y comisiones.

Todas las tablas son nuevas y no alteran el esquema ni comportamiento de las tablas existentes.
"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timeutil import utcnow
from app.db.base import Base

MONEY = Numeric(10, 2)


class Seller(Base):
    """Vendedor registrado vía WhatsApp para solicitar recojos (primera milla)."""

    __tablename__ = "sellers"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True, index=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(String(240), default="")
    zone: Mapped[str] = mapped_column(String(80), default="Centro")
    seller_type: Mapped[str] = mapped_column(String(30), default="domicilio_particular")  # local_comercial | domicilio_particular
    trusted_center_name: Mapped[str] = mapped_column(String(140), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Courier(Base):
    """Repartidor independiente (moto o bici) que opera únicamente desde el Chat IA de WhatsApp."""

    __tablename__ = "couriers"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    vehicle_type: Mapped[str] = mapped_column(String(16), default="moto")  # moto | bici
    zones: Mapped[list] = mapped_column(JSON, default=list)  # ej. ["Centro", "Miraflores", "Sopocachi"]
    status: Mapped[str] = mapped_column(
        String(30), default="pendiente_verificacion", index=True
    )  # pendiente_verificacion | activo | suspendido
    accepted_liability: Mapped[bool] = mapped_column(Boolean, default=False)
    avg_rating: Mapped[float] = mapped_column(Float, default=5.0)
    rating_count: Mapped[int] = mapped_column(Integer, default=0)
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notes: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    documents: Mapped[list["CourierDocument"]] = relationship(
        back_populates="courier", order_by="CourierDocument.id", cascade="all, delete-orphan"
    )


class CourierDocument(Base):
    """Documentos de verificación del repartidor: CI (anverso/reverso), REJAP y foto de vehículo."""

    __tablename__ = "courier_documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    courier_id: Mapped[int] = mapped_column(ForeignKey("couriers.id"), index=True)
    doc_type: Mapped[str] = mapped_column(String(24))  # ci | ci_anverso | ci_reverso | rejap | vehiculo
    media_ref: Mapped[str] = mapped_column(Text)  # WhatsApp media_id, URL o data:image/jpeg;base64,...
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    courier: Mapped[Courier] = relationship(back_populates="documents")


class PartnerPackageCenter(Base):
    """Directorio curado de paqueterías aliadas en La Paz."""

    __tablename__ = "partner_package_centers"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(140), unique=True, index=True)
    zone: Mapped[str] = mapped_column(String(80), index=True)
    address: Mapped[str] = mapped_column(String(240), default="")
    opening_hours: Mapped[str] = mapped_column(String(140), default="Lun-Sáb 09:00 a 19:00")
    phone: Mapped[str] = mapped_column(String(30), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    notes: Mapped[str] = mapped_column(String(240), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    prices: Mapped[list["PartnerPrice"]] = relationship(
        back_populates="center", order_by="PartnerPrice.id", cascade="all, delete-orphan"
    )


class PartnerPrice(Base):
    """Rangos de precio por peso para cada paquetería aliada (1-2kg, 3-5kg, +5kg)."""

    __tablename__ = "partner_prices"
    __table_args__ = (UniqueConstraint("center_id", "weight_tier", name="uq_partner_price_tier"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    center_id: Mapped[int] = mapped_column(ForeignKey("partner_package_centers.id"), index=True)
    weight_tier: Mapped[str] = mapped_column(String(20))  # 1-2kg | 3-5kg | +5kg
    min_price_bs: Mapped[Decimal] = mapped_column(MONEY)
    max_price_bs: Mapped[Decimal] = mapped_column(MONEY)
    center: Mapped[PartnerPackageCenter] = relationship(back_populates="prices")


class PickupRequest(Base):
    """Cotización y solicitud de recojo a domicilio del vendedor (primera milla)."""

    __tablename__ = "pickup_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True, index=True)
    seller_id: Mapped[int | None] = mapped_column(ForeignKey("sellers.id"), nullable=True, index=True)
    seller_phone: Mapped[str] = mapped_column(String(20), index=True)
    seller_name: Mapped[str] = mapped_column(String(120), default="")
    seller_type: Mapped[str] = mapped_column(String(30), default="domicilio_particular")
    pickup_address: Mapped[str] = mapped_column(String(240), default="")
    pickup_zone: Mapped[str] = mapped_column(String(80), default="Centro")
    extra_km: Mapped[float] = mapped_column(Float, default=0.0)
    weight_kg: Mapped[float] = mapped_column(Float, default=1.0)
    oversized: Mapped[bool] = mapped_column(Boolean, default=False)
    num_items: Mapped[int] = mapped_column(Integer, default=1)
    restricted_window: Mapped[bool] = mapped_column(Boolean, default=False)
    time_window: Mapped[str] = mapped_column(String(120), default="")
    # Destino (paquetería)
    partner_center_id: Mapped[int | None] = mapped_column(ForeignKey("partner_package_centers.id"), nullable=True)
    destination_center_name: Mapped[str] = mapped_column(String(140), default="")
    package_description: Mapped[str] = mapped_column(String(240), default="")
    # Datos del comprador y contenido declarado por el vendedor (registro previo sin formulario)
    buyer_id: Mapped[int | None] = mapped_column(ForeignKey("buyers.id"), nullable=True, index=True)
    buyer_name: Mapped[str] = mapped_column(String(120), default="")
    buyer_phone: Mapped[str] = mapped_column(String(20), default="", index=True)
    buyer_zone: Mapped[str] = mapped_column(String(80), default="")
    buyer_address: Mapped[str] = mapped_column(String(240), default="")
    declared_content: Mapped[str] = mapped_column(String(300), default="")
    cod_on_delivery: Mapped[bool] = mapped_column(Boolean, default=False)
    cod_amount_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    # Desglose de costos en Bs
    base_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    distance_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    weight_volume_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    batch_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    window_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    courier_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    center_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    optional_delivery_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    platform_commission_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("3.00"))
    total_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    status: Mapped[str] = mapped_column(
        String(30), default="confirmado", index=True
    )  # cotizado | confirmado | esperando_cliente | cancelado
    # paqueteria: vendedor → repartidor → paquetería | inmediato: vendedor → repartidor → cliente
    service_mode: Mapped[str] = mapped_column(String(16), default="paqueteria", server_default="paqueteria")
    pickup_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    pickup_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    dest_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    dest_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"), server_default="0")
    # Fecha y hora exacta pedida para el recojo (UTC). Vacío = lo antes posible
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    # Créditos prepagados que consumió este pedido (modo prepago); se devuelven si se cancela
    service_credits: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    buyer_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    items: Mapped[list["PickupItem"]] = relationship(
        back_populates="request", order_by="PickupItem.id", cascade="all, delete-orphan"
    )


class PickupItem(Base):
    """Cada paquete individual dentro de un mismo recojo (soporta múltiples compradores por recojo)."""

    __tablename__ = "pickup_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("pickup_requests.id"), index=True)
    buyer_id: Mapped[int | None] = mapped_column(ForeignKey("buyers.id"), nullable=True, index=True)
    buyer_name: Mapped[str] = mapped_column(String(120), default="")
    buyer_phone: Mapped[str] = mapped_column(String(20), default="", index=True)
    buyer_zone: Mapped[str] = mapped_column(String(80), default="")
    buyer_address: Mapped[str] = mapped_column(String(240), default="")
    declared_content: Mapped[str] = mapped_column(String(300), default="")
    weight_kg: Mapped[float] = mapped_column(Float, default=1.0)
    cod_on_delivery: Mapped[bool] = mapped_column(Boolean, default=False)
    cod_amount_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    package_id: Mapped[int | None] = mapped_column(ForeignKey("packages.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    request: Mapped[PickupRequest] = relationship(back_populates="items")


class Pickup(Base):
    """Ejecución operativa del recojo asignado a un repartidor."""

    __tablename__ = "pickups"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("pickup_requests.id"), unique=True, index=True)
    courier_id: Mapped[int | None] = mapped_column(ForeignKey("couriers.id"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(36), default="pendiente_asignacion", index=True
    )  # pendiente_asignacion | repartidor_asignado | recogido | entregado_en_paqueteria | cancelado
    assigned_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # admin = lo asignó la central | repartidor = el repartidor lo tomó desde su portal
    claimed_via: Mapped[str] = mapped_column(String(16), default="", server_default="")
    picked_up_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delivered_to_center_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    package_id: Mapped[int | None] = mapped_column(ForeignKey("packages.id"), nullable=True, index=True)
    intake_qr_validated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    intake_qr_scanned_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    notes: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    request: Mapped[PickupRequest] = relationship()
    courier: Mapped[Courier | None] = relationship()


class DeliveryRequest(Base):
    """Solicitud y cotización de entrega a domicilio al cliente final (última milla)."""

    __tablename__ = "delivery_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True, index=True)
    package_id: Mapped[int | None] = mapped_column(ForeignKey("packages.id"), nullable=True, index=True)
    buyer_phone: Mapped[str] = mapped_column(String(20), index=True)
    buyer_name: Mapped[str] = mapped_column(String(120), default="")
    delivery_address: Mapped[str] = mapped_column(String(240), default="")
    delivery_zone: Mapped[str] = mapped_column(String(80), default="Centro")
    vehicle_type: Mapped[str] = mapped_column(String(16), default="moto")  # moto | bici
    extra_km: Mapped[float] = mapped_column(Float, default=0.0)
    is_night: Mapped[bool] = mapped_column(Boolean, default=False)
    # Fecha y hora exacta pedida para la entrega (UTC). Vacío = lo antes posible
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    # Desglose de costos en Bs
    base_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    distance_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    night_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    courier_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    center_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    platform_commission_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("3.00"))
    total_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    status: Mapped[str] = mapped_column(String(30), default="confirmado", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Delivery(Base):
    """Ejecución operativa de entrega a domicilio (última milla) y auditoría QR/PIN."""

    __tablename__ = "deliveries"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("delivery_requests.id"), unique=True, index=True)
    package_id: Mapped[int | None] = mapped_column(ForeignKey("packages.id"), nullable=True, index=True)
    courier_id: Mapped[int | None] = mapped_column(ForeignKey("couriers.id"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(30), default="pendiente_asignacion", index=True
    )  # pendiente_asignacion | asignado | en_camino | entregado | rechazado | cancelado
    assigned_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    claimed_via: Mapped[str] = mapped_column(String(16), default="", server_default="")
    picked_from_center_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Validación QR / PIN sin alterar la tabla qr_tokens existente
    qr_token_id: Mapped[int | None] = mapped_column(ForeignKey("qr_tokens.id"), nullable=True)
    qr_validated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    qr_validated_by_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    validation_method: Mapped[str] = mapped_column(String(24), default="")  # qr | pin | evidencia_foto
    notes: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    request: Mapped[DeliveryRequest] = relationship()
    courier: Mapped[Courier | None] = relationship()


class TransferEvidence(Base):
    """Foto de evidencia obligatoria en cada punto de transferencia de custodia."""

    __tablename__ = "transfer_evidence"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_kind: Mapped[str] = mapped_column(String(16), index=True)  # pickup | delivery
    order_id: Mapped[int] = mapped_column(Integer, index=True)
    courier_id: Mapped[int] = mapped_column(ForeignKey("couriers.id"), index=True)
    stage: Mapped[str] = mapped_column(
        String(36)
    )  # vendedor_repartidor | repartidor_paqueteria | paqueteria_repartidor | repartidor_cliente
    media_ref: Mapped[str] = mapped_column(String(300))
    caption: Mapped[str] = mapped_column(String(240), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CourierRating(Base):
    """Calificación 1–5 estrellas al repartidor; promedio < 4.0 bloquea asignaciones por 7 días."""

    __tablename__ = "courier_ratings"
    id: Mapped[int] = mapped_column(primary_key=True)
    courier_id: Mapped[int] = mapped_column(ForeignKey("couriers.id"), index=True)
    order_kind: Mapped[str] = mapped_column(String(16))  # pickup | delivery
    order_id: Mapped[int] = mapped_column(Integer)
    rater_phone: Mapped[str] = mapped_column(String(20))
    stars: Mapped[int] = mapped_column(Integer)  # 1..5
    comment: Mapped[str] = mapped_column(String(240), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PlatformCommission(Base):
    """Comisiones de plataforma registradas por separado de tarifas de paquetería y repartidor."""

    __tablename__ = "platform_commissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True, index=True)
    order_kind: Mapped[str] = mapped_column(String(20), index=True)  # recojo | entrega | recepcion
    order_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    package_id: Mapped[int | None] = mapped_column(ForeignKey("packages.id"), nullable=True, index=True)
    order_code: Mapped[str] = mapped_column(String(24), default="")
    commission_bs: Mapped[Decimal] = mapped_column(MONEY)  # Bs 3 recojo, Bs 3 entrega, Bs 0 recepción
    courier_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    center_fee_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class PinToken(Base):
    """PIN de respaldo de 6 dígitos (hash SHA-256) de un solo uso si el cliente no tiene su QR."""

    __tablename__ = "pin_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_id: Mapped[int] = mapped_column(ForeignKey("deliveries.id"), index=True)
    package_id: Mapped[int | None] = mapped_column(ForeignKey("packages.id"), nullable=True, index=True)
    pin_hash: Mapped[str] = mapped_column(String(64), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    used_by_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LogisticsIncident(Base):
    """Incidentes operativos: QR/PIN inválido, paquete perdido o entrega rechazada."""

    __tablename__ = "logistics_incidents"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True, index=True)
    order_kind: Mapped[str] = mapped_column(String(20), default="delivery")  # pickup | delivery | general
    order_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    courier_id: Mapped[int | None] = mapped_column(ForeignKey("couriers.id"), nullable=True, index=True)
    incident_type: Mapped[str] = mapped_column(
        String(36), index=True
    )  # qr_invalido | pin_invalido | entrega_rechazada | paquete_perdido
    detail: Mapped[str] = mapped_column(Text, default="")
    reported_by_phone: Mapped[str] = mapped_column(String(20), default="")
    status: Mapped[str] = mapped_column(String(20), default="abierto", index=True)  # abierto | resuelto
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class OrderPayment(Base):
    """Cobro registrado por el repartidor al escanear el QR: el vendedor paga el recojo y, en envío inmediato,
    el cliente paga la entrega. Método: efectivo o qr (QR de cobro de la plataforma)."""

    __tablename__ = "order_payments"
    __table_args__ = (UniqueConstraint("pickup_id", "payer", name="uq_order_payments_pickup_payer"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    pickup_id: Mapped[int] = mapped_column(ForeignKey("pickups.id"), index=True)
    order_code: Mapped[str] = mapped_column(String(20), default="")
    payer: Mapped[str] = mapped_column(String(16))  # vendedor | cliente
    payer_phone: Mapped[str] = mapped_column(String(20), default="")
    method: Mapped[str] = mapped_column(String(16))  # efectivo | qr
    amount_bs: Mapped[Decimal] = mapped_column(MONEY)
    # Parte de Saturna dentro de este cobro (comisión). Si fue en efectivo, el repartidor la debe a la plataforma.
    commission_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"), server_default="0")
    courier_id: Mapped[int | None] = mapped_column(ForeignKey("couriers.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CourierSettlement(Base):
    """Pago de liquidación: monto > 0 = el repartidor pagó su deuda a Saturna; < 0 = Saturna le pagó al repartidor."""

    __tablename__ = "courier_settlements"
    id: Mapped[int] = mapped_column(primary_key=True)
    courier_id: Mapped[int] = mapped_column(ForeignKey("couriers.id"), index=True)
    amount_bs: Mapped[Decimal] = mapped_column(MONEY)
    method: Mapped[str] = mapped_column(String(16), default="qr")
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SellerCreditEntry(Base):
    """Movimiento de créditos prepagados del vendedor (modo prepago). 1 crédito = 1 paquete.

    delta > 0: compra (pagada por QR a Saturna) o regalo de bienvenida; delta < 0: consumo de un pedido;
    devolución de un pedido cancelado = delta > 0 con motivo "devolucion".
    """

    __tablename__ = "seller_credit_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    seller_id: Mapped[int] = mapped_column(ForeignKey("sellers.id"), index=True)
    delta: Mapped[int] = mapped_column(Integer)
    amount_bs: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    reason: Mapped[str] = mapped_column(String(20))  # bienvenida | compra | consumo | devolucion | ajuste
    order_code: Mapped[str] = mapped_column(String(24), default="")
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
