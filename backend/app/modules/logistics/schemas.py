"""Esquemas Pydantic para endpoints aditivos de logística (primera y última milla)."""
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class SellerRegisterIn(BaseModel):
    phone: str = Field(min_length=7, max_length=25)
    name: str = Field(min_length=2, max_length=120)
    address: str = Field(default="", max_length=240)
    zone: str = Field(default="Centro", max_length=80)
    seller_type: Literal["local_comercial", "domicilio_particular"] = "domicilio_particular"
    trusted_center_name: str = Field(default="", max_length=140)


class PickupQuoteIn(BaseModel):
    seller_type: Literal["local_comercial", "domicilio_particular"] = "domicilio_particular"
    zone: str = Field(default="Centro", max_length=80)
    extra_km: float = Field(default=0.0, ge=0.0, le=50.0)
    weight_kg: float = Field(default=1.0, ge=0.1, le=100.0)
    oversized: bool = False
    num_items: int = Field(default=1, ge=1, le=50)
    restricted_window: bool = False
    center_fee_bs: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    optional_delivery_fee_bs: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))


class PickupItemIn(BaseModel):
    buyer_name: str = Field(default="", max_length=120)
    buyer_phone: str = Field(default="", max_length=25)
    buyer_zone: str = Field(default="", max_length=80)
    buyer_address: str = Field(default="", max_length=240)
    declared_content: str = Field(default="", max_length=300)
    weight_kg: float = Field(default=1.0, ge=0.1, le=100.0)
    cod_on_delivery: bool = False
    cod_amount_bs: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))


class PickupCreateIn(PickupQuoteIn):
    seller_phone: str = Field(min_length=7, max_length=25)
    seller_name: str = Field(default="", max_length=120)
    pickup_address: str = Field(min_length=3, max_length=240)
    time_window: str = Field(default="", max_length=120)
    # Fecha y hora exacta del recojo en hora de Bolivia, "AAAA-MM-DD HH:MM" (vacío = lo antes posible)
    scheduled_at_local: str = Field(default="", max_length=20)
    partner_center_id: int | None = None
    destination_center_name: str = Field(default="", max_length=140)
    package_description: str = Field(default="", max_length=240)
    buyer_name: str = Field(default="", max_length=120)
    buyer_phone: str = Field(default="", max_length=25)
    buyer_zone: str = Field(default="", max_length=80)
    buyer_address: str = Field(default="", max_length=240)
    declared_content: str = Field(default="", max_length=300)
    cod_on_delivery: bool = False
    cod_amount_bs: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    items: list[PickupItemIn] = Field(default_factory=list)


class DeliveryQuoteIn(BaseModel):
    vehicle_type: Literal["moto", "bici"] = "moto"
    zone: str = Field(default="Centro", max_length=80)
    extra_km: float = Field(default=0.0, ge=0.0, le=50.0)
    is_night: bool | None = None
    center_fee_bs: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))


class DeliveryCreateIn(DeliveryQuoteIn):
    # Fecha y hora exacta de la entrega en hora de Bolivia, "AAAA-MM-DD HH:MM" (vacío = lo antes posible)
    scheduled_at_local: str = Field(default="", max_length=20)
    package_id: int | None = None
    package_code: str = Field(default="", max_length=20)
    buyer_phone: str = Field(min_length=7, max_length=25)
    buyer_name: str = Field(default="", max_length=120)
    delivery_address: str = Field(min_length=3, max_length=240)


class CourierRegisterIn(BaseModel):
    phone: str = Field(min_length=7, max_length=25)
    name: str = Field(min_length=2, max_length=120)
    ci_number: str = Field(default="", max_length=40)
    vehicle_type: Literal["moto", "bici", "scooter"] = "moto"
    zones: list[str] = Field(default_factory=lambda: ["Centro"])
    accepted_liability: bool = False
    ci_media_ref: str = Field(default="", max_length=500000)
    ci_front_media_ref: str = Field(default="", max_length=500000)
    ci_back_media_ref: str = Field(default="", max_length=500000)
    rejap_media_ref: str = Field(default="", max_length=500000)
    vehicle_media_ref: str = Field(default="", max_length=500000)


class CourierStatusPatch(BaseModel):
    status: Literal["pendiente_verificacion", "activo", "suspendido"]
    notes: str = Field(default="", max_length=300)
    unblock: bool = False


class AssignCourierIn(BaseModel):
    courier_id: int


class EvidenceIn(BaseModel):
    order_kind: Literal["pickup", "delivery"]
    order_id: int
    # Ignorado en la API: se usa el repartidor de la sesión
    courier_phone: str = Field(default="", max_length=25)
    stage: Literal[
        "vendedor_repartidor",
        "repartidor_paqueteria",
        "paqueteria_repartidor",
        "repartidor_cliente",
    ]
    media_ref: str = Field(min_length=2, max_length=300)
    caption: str = Field(default="", max_length=240)


class ValidateDeliveryQRIn(BaseModel):
    delivery_id: int
    # Ignorado: el repartidor se toma de su sesión (token). Se mantiene por compatibilidad.
    courier_phone: str = Field(default="", max_length=25)
    token: str = Field(min_length=4, max_length=200)


class ValidateDeliveryPINIn(BaseModel):
    delivery_id: int
    courier_phone: str = Field(default="", max_length=25)
    pin: str = Field(min_length=6, max_length=6)


class RatingIn(BaseModel):
    order_kind: Literal["pickup", "delivery"]
    order_id: int
    rater_phone: str = Field(min_length=7, max_length=25)
    stars: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=240)


class PartnerPriceIn(BaseModel):
    weight_tier: Literal["1-2kg", "3-5kg", "+5kg"]
    min_price_bs: Decimal = Field(ge=Decimal("0.00"))
    max_price_bs: Decimal = Field(ge=Decimal("0.00"))


class PartnerCreateIn(BaseModel):
    name: str = Field(min_length=2, max_length=140)
    zone: str = Field(min_length=2, max_length=80)
    address: str = Field(default="", max_length=240)
    opening_hours: str = Field(default="Lun-Sáb 09:00 a 19:00", max_length=140)
    phone: str = Field(default="", max_length=30)
    notes: str = Field(default="", max_length=240)
    active: bool = True
    prices: list[PartnerPriceIn] = Field(default_factory=list)


class PartnerUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=140)
    zone: str | None = Field(default=None, min_length=2, max_length=80)
    address: str | None = Field(default=None, max_length=240)
    opening_hours: str | None = Field(default=None, max_length=140)
    phone: str | None = Field(default=None, max_length=30)
    notes: str | None = Field(default=None, max_length=240)
    active: bool | None = None
    prices: list[PartnerPriceIn] | None = None


class IncidentCreateIn(BaseModel):
    order_kind: Literal["pickup", "delivery", "general"] = "delivery"
    order_id: int | None = None
    courier_id: int | None = None
    incident_type: Literal["qr_invalido", "pin_invalido", "entrega_rechazada", "paquete_perdido"]
    detail: str = Field(min_length=3, max_length=500)
    reported_by_phone: str = Field(default="", max_length=25)


class IncidentPatchIn(BaseModel):
    status: Literal["abierto", "resuelto"]


class FeatureFlagsOut(BaseModel):
    first_mile_pickup: bool
    last_mile_delivery: bool
    couriers: bool
    partner_directory: bool
    logistics_admin: bool
    superadmin_panel: bool = True
    intake_qr: bool = True
    partner_ops_panel: bool = True
    courier_portal: bool = True
    qr_events: bool = True
    updated_at: datetime | None = None
