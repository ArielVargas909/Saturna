"""Rutas REST aditivas para primera milla (recojo), última milla (entrega), repartidores, aliadas y panel admin.

Ningún endpoint existente de Saturna es modificado ni reemplazado.
"""
from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.deps import DB, CurrentUser
from app.core.timeutil import parse_pickup_datetime_utc, utcnow
from app.models import Tenant
from app.modules.logistics import partners as partners_svc
from app.modules.logistics import pricing, qr_delivery, service
from app.modules.logistics.models import (
    Courier,
    Delivery,
    LogisticsIncident,
    Pickup,
    PlatformCommission,
    Seller,
    TransferEvidence,
)
from app.modules.logistics.rbac_models import IntakeQRToken
from app.modules.logistics.schemas import (
    AssignCourierIn,
    CourierRegisterIn,
    CourierStatusPatch,
    DeliveryCreateIn,
    DeliveryQuoteIn,
    EvidenceIn,
    FeatureFlagsOut,
    IncidentCreateIn,
    IncidentPatchIn,
    PartnerCreateIn,
    PartnerUpdateIn,
    PickupCreateIn,
    PickupQuoteIn,
    RatingIn,
    SellerRegisterIn,
    ValidateDeliveryPINIn,
    ValidateDeliveryQRIn,
)
from app.modules.logistics.superadmin_auth import CurrentCourier, CurrentSuperAdmin
from app.modules.qr import service as qr_service

router = APIRouter(tags=["logistics"])


def _parse_local_schedule(raw: str):
    """'AAAA-MM-DD HH:MM' en hora de Bolivia → UTC ingenuo (None si viene vacío)."""
    if not (raw or "").strip():
        return None
    dt = parse_pickup_datetime_utc("", iso_hint=raw)
    if dt is None:
        raise HTTPException(422, "Fecha y hora programada inválida: usa el formato AAAA-MM-DD HH:MM (hora de Bolivia).")
    return dt


def _require_flag(flag_attr: str, label: str) -> None:
    if not getattr(get_settings(), flag_attr, False):
        raise HTTPException(404, f"Módulo '{label}' desactivado por configuración (feature flag).")


@router.get("/logistics/features", response_model=FeatureFlagsOut)
def get_feature_flags():
    s = get_settings()
    return FeatureFlagsOut(
        first_mile_pickup=s.feature_first_mile_pickup,
        last_mile_delivery=s.feature_last_mile_delivery,
        couriers=s.feature_couriers,
        partner_directory=s.feature_partner_directory,
        logistics_admin=s.feature_logistics_admin,
        superadmin_panel=s.feature_superadmin_panel,
        intake_qr=s.feature_intake_qr,
        partner_ops_panel=s.feature_partner_ops_panel,
        courier_portal=s.feature_courier_portal,
        qr_events=s.feature_qr_events,
        updated_at=utcnow(),
    )


# ---------------- Cotizadores y Directorio de Aliadas ----------------
@router.post("/logistics/quote/pickup")
def quote_pickup(data: PickupQuoteIn):
    _require_flag("feature_first_mile_pickup", "recojo primera milla")
    q = pricing.quote_pickup(**data.model_dump())
    return {
        "tipo_vendedor": q["tipo_vendedor"],
        "zona": q["zona"],
        "en_radio_urbano_consolidado": q["en_radio_urbano_consolidado"],
        "total_bs": q["desglose_bs"]["total"],
        "moneda": "Bs",
    }


@router.post("/logistics/quote/delivery")
def quote_delivery(data: DeliveryQuoteIn):
    _require_flag("feature_last_mile_delivery", "entrega última milla")
    q = pricing.quote_delivery(**data.model_dump())
    return {
        "vehiculo": q["vehiculo"],
        "zona": q["zona"],
        "horario_nocturno": q["horario_nocturno"],
        "total_bs": q["desglose_bs"]["total"],
        "moneda": "Bs",
    }


@router.get("/logistics/partners")
def list_partners(db: DB, zone: str = "", weight_kg: float = 1.0, q: str = ""):
    _require_flag("feature_partner_directory", "directorio de aliadas")
    return partners_svc.recommend_partners(db, zone=zone, weight_kg=weight_kg, requested_name=q)


# ---------------- Vendedor & Recojos (Primera Milla) ----------------
@router.post("/logistics/sellers", status_code=201)
def register_seller(data: SellerRegisterIn, db: DB, _user: CurrentUser):
    _require_flag("feature_first_mile_pickup", "recojo primera milla")
    s = service.register_seller(db, **data.model_dump())
    return {
        "id": s.id,
        "phone": s.phone,
        "name": s.name,
        "address": s.address,
        "zone": s.zone,
        "seller_type": s.seller_type,
        "trusted_center_name": s.trusted_center_name,
    }


@router.post("/logistics/pickups", status_code=201)
def create_pickup(data: PickupCreateIn, db: DB, _user: CurrentUser):
    _require_flag("feature_first_mile_pickup", "recojo primera milla")
    req, pickup, quote = service.create_pickup_order(
        db,
        seller_phone=data.seller_phone,
        seller_name=data.seller_name,
        seller_type=data.seller_type,
        pickup_address=data.pickup_address,
        pickup_zone=data.zone,
        extra_km=data.extra_km,
        weight_kg=data.weight_kg,
        oversized=data.oversized,
        num_items=data.num_items,
        restricted_window=data.restricted_window,
        time_window=data.time_window,
        partner_center_id=data.partner_center_id,
        destination_center_name=data.destination_center_name,
        package_description=data.package_description,
        buyer_name=data.buyer_name,
        buyer_phone=data.buyer_phone,
        buyer_zone=data.buyer_zone,
        buyer_address=data.buyer_address,
        declared_content=data.declared_content,
        cod_on_delivery=data.cod_on_delivery,
        cod_amount_bs=data.cod_amount_bs,
        items=[i.model_dump() for i in data.items],
        center_fee_bs=data.center_fee_bs,
        optional_delivery_fee_bs=data.optional_delivery_fee_bs,
        scheduled_at=_parse_local_schedule(data.scheduled_at_local),
    )
    out = {
        "pickup_id": pickup.id,
        "request_id": req.id,
        "code": req.code,
        "status": pickup.status,
        "destination_center_name": req.destination_center_name,
        "paquetes_registrados": quote.get("paquetes_registrados", req.num_items),
        "total_bs": quote["desglose_bs"]["total"],
    }
    if quote.get("qr_ingreso_token"):
        out["qr_ingreso_token"] = quote["qr_ingreso_token"]
    return out


# ---------------- Entregas a domicilio (Última Milla) ----------------
@router.post("/logistics/deliveries", status_code=201)
def create_delivery(data: DeliveryCreateIn, db: DB, _user: CurrentUser):
    _require_flag("feature_last_mile_delivery", "entrega última milla")
    req, delivery, quote = service.create_delivery_order(
        db,
        buyer_phone=data.buyer_phone,
        buyer_name=data.buyer_name,
        delivery_address=data.delivery_address,
        delivery_zone=data.zone,
        vehicle_type=data.vehicle_type,
        extra_km=data.extra_km,
        is_night=data.is_night,
        package_id=data.package_id,
        package_code=data.package_code,
        center_fee_bs=data.center_fee_bs,
        scheduled_at=_parse_local_schedule(data.scheduled_at_local),
    )
    return {
        "delivery_id": delivery.id,
        "request_id": req.id,
        "code": req.code,
        "package_id": delivery.package_id,
        "status": delivery.status,
        "total_bs": quote["desglose_bs"]["total"],
    }


@router.post("/logistics/deliveries/validate-qr")
def validate_delivery_qr(data: ValidateDeliveryQRIn, db: DB, courier: CurrentCourier):
    _require_flag("feature_last_mile_delivery", "entrega última milla")
    res = qr_delivery.validate_qr_for_delivery(
        db,
        delivery_id=data.delivery_id,
        courier_phone=courier.phone,
        token=data.token,
    )
    if not res.get("ok"):
        raise HTTPException(409, res.get("error", "QR inválido"))
    return res


@router.post("/logistics/deliveries/{delivery_id}/backup-pin")
def create_backup_pin(delivery_id: int, db: DB, _user: CurrentUser, buyer_phone: str = ""):
    """La paquetería genera un PIN de respaldo: se envía SOLO al WhatsApp del cliente (nunca se devuelve aquí,
    así ni el personal ni el repartidor pueden cerrar la entrega sin el cliente)."""
    _require_flag("feature_last_mile_delivery", "entrega última milla")
    res = qr_delivery.generate_backup_pin(
        db,
        delivery_id=delivery_id,
        buyer_phone=buyer_phone or None,
        send_to_buyer=True,
    )
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "No se pudo generar el PIN"))
    res.pop("pin", None)
    return res


@router.post("/logistics/deliveries/validate-pin")
def validate_delivery_pin(data: ValidateDeliveryPINIn, db: DB, courier: CurrentCourier):
    _require_flag("feature_last_mile_delivery", "entrega última milla")
    res = qr_delivery.validate_pin_for_delivery(
        db,
        delivery_id=data.delivery_id,
        courier_phone=courier.phone,
        pin=data.pin,
    )
    if not res.get("ok"):
        raise HTTPException(409, res.get("error", "PIN inválido"))
    return res


# ---------------- Repartidores, Evidencias y Calificaciones ----------------
@router.post("/logistics/couriers/register", status_code=201)
def register_courier(data: CourierRegisterIn, db: DB):
    _require_flag("feature_couriers", "repartidores")
    c = service.register_courier(db, **data.model_dump())
    return {
        "id": c.id,
        "phone": c.phone,
        "name": c.name,
        "vehicle_type": c.vehicle_type,
        "zones": c.zones,
        "status": c.status,
        "accepted_liability": c.accepted_liability,
        "documents": [{"id": d.id, "doc_type": d.doc_type, "media_ref": d.media_ref} for d in c.documents],
    }


@router.post("/logistics/evidence", status_code=201)
def submit_evidence(data: EvidenceIn, db: DB, courier: CurrentCourier):
    """Solo el repartidor autenticado registra evidencia, y solo de SUS pedidos (antes era público)."""
    _require_flag("feature_couriers", "repartidores")
    payload = data.model_dump()
    payload["courier_phone"] = courier.phone
    return service.record_transfer_evidence(db, **payload)


@router.post("/logistics/ratings", status_code=201)
def submit_rating(data: RatingIn, db: DB, _user: CurrentUser):
    _require_flag("feature_couriers", "repartidores")
    return service.rate_courier(db, **data.model_dump())


@router.get("/logistics/intake-qr/image/{token}.png")
def intake_qr_image(token: str, db: DB):
    _require_flag("feature_intake_qr", "QR de ingreso")
    row = db.scalar(select(IntakeQRToken).where(IntakeQRToken.token_hash == qr_service.hash_token(token)))
    if row is None or row.used_at is not None or row.expires_at <= utcnow():
        raise HTTPException(404, "QR de ingreso inválido o expirado")
    return Response(content=qr_service.qr_png_bytes(token), media_type="image/png")


@router.get("/logistics/orders/status")
def order_status(db: DB, code: str = "", phone: str = ""):
    return service.get_order_status(db, code=code, phone=phone)


# ---------------- Panel Admin Mínimo (Módulo 7 — solo Propietario) ----------------
def _serialize_pickup(p: Pickup, evidences: list[TransferEvidence]) -> dict:
    req = p.request
    return {
        "id": p.id,
        "code": req.code,
        "status": p.status,
        "seller_name": req.seller_name,
        "seller_phone": req.seller_phone,
        "seller_type": req.seller_type,
        "pickup_address": req.pickup_address,
        "pickup_zone": req.pickup_zone,
        "num_items": req.num_items,
        "weight_kg": req.weight_kg,
        "destination_center_name": req.destination_center_name,
        "courier_id": p.courier_id,
        "courier_name": p.courier.name if p.courier else None,
        "courier_fee_bs": float(req.courier_fee_bs),
        "center_fee_bs": float(req.center_fee_bs),
        "platform_commission_bs": float(req.platform_commission_bs),
        "total_bs": float(req.total_bs),
        "created_at": p.created_at,
        "evidence_count": len(evidences),
    }


def _serialize_delivery(d: Delivery, evidences: list[TransferEvidence]) -> dict:
    req = d.request
    return {
        "id": d.id,
        "code": req.code,
        "package_id": d.package_id,
        "status": d.status,
        "buyer_name": req.buyer_name,
        "buyer_phone": req.buyer_phone,
        "delivery_address": req.delivery_address,
        "delivery_zone": req.delivery_zone,
        "vehicle_type": req.vehicle_type,
        "is_night": req.is_night,
        "courier_id": d.courier_id,
        "courier_name": d.courier.name if d.courier else None,
        "validation_method": d.validation_method,
        "qr_validated_at": d.qr_validated_at,
        "qr_validated_by_phone": d.qr_validated_by_phone,
        "courier_fee_bs": float(req.courier_fee_bs),
        "center_fee_bs": float(req.center_fee_bs),
        "platform_commission_bs": float(req.platform_commission_bs),
        "total_bs": float(req.total_bs),
        "created_at": d.created_at,
        "evidence_count": len(evidences),
    }


@router.get("/admin/logistics/overview")
def admin_overview(db: DB, _admin: CurrentSuperAdmin):
    _require_flag("feature_logistics_admin", "panel admin logística")
    pickups = db.scalars(
        select(Pickup)
        .options(selectinload(Pickup.request), selectinload(Pickup.courier))
        .order_by(Pickup.id.desc())
        .limit(100)
    ).all()
    deliveries = db.scalars(
        select(Delivery)
        .options(selectinload(Delivery.request), selectinload(Delivery.courier))
        .order_by(Delivery.id.desc())
        .limit(100)
    ).all()
    ev_rows = db.scalars(select(TransferEvidence)).all()
    ev_by_key: dict[tuple[str, int], list[TransferEvidence]] = {}
    for ev in ev_rows:
        ev_by_key.setdefault((ev.order_kind, ev.order_id), []).append(ev)

    couriers = db.scalars(
        select(Courier).options(selectinload(Courier.documents)).order_by(Courier.id.desc())
    ).all()
    commissions = db.scalars(select(PlatformCommission).order_by(PlatformCommission.id.desc()).limit(200)).all()
    incidents = db.scalars(select(LogisticsIncident).order_by(LogisticsIncident.id.desc()).limit(100)).all()
    partners = partners_svc.list_partners(db, active_only=False)
    sellers_count = len(db.scalars(select(Seller.id)).all())

    total_commission_bs = sum(float(c.commission_bs) for c in commissions)
    return {
        "summary": {
            "pickups_total": len(pickups),
            "deliveries_total": len(deliveries),
            "couriers_active": sum(1 for c in couriers if c.status == "activo"),
            "couriers_pending": sum(1 for c in couriers if c.status == "pendiente_verificacion"),
            "partners_active": sum(1 for p in partners if p.active),
            "sellers_total": sellers_count,
            "open_incidents": sum(1 for i in incidents if i.status == "abierto"),
            "total_commission_bs": round(total_commission_bs, 2),
        },
        "pickups": [_serialize_pickup(p, ev_by_key.get(("pickup", p.id), [])) for p in pickups],
        "deliveries": [_serialize_delivery(d, ev_by_key.get(("delivery", d.id), [])) for d in deliveries],
        "couriers": [
            {
                "id": c.id,
                "phone": c.phone,
                "name": c.name,
                "vehicle_type": c.vehicle_type,
                "zones": c.zones,
                "status": c.status,
                "accepted_liability": c.accepted_liability,
                "avg_rating": c.avg_rating,
                "rating_count": c.rating_count,
                "blocked_until": c.blocked_until,
                "eligible": service.is_courier_eligible(c)[0],
                "notes": c.notes,
                "documents": [
                    {"id": d.id, "doc_type": d.doc_type, "media_ref": d.media_ref, "verified": d.verified}
                    for d in c.documents
                ],
            }
            for c in couriers
        ],
        "partners": [partners_svc.serialize_partner(p) for p in partners],
        "commissions": [
            {
                "id": cm.id,
                "order_kind": cm.order_kind,
                "order_id": cm.order_id,
                "order_code": cm.order_code,
                "commission_bs": float(cm.commission_bs),
                "courier_fee_bs": float(cm.courier_fee_bs),
                "center_fee_bs": float(cm.center_fee_bs),
                "created_at": cm.created_at,
            }
            for cm in commissions
        ],
        "incidents": [
            {
                "id": inc.id,
                "order_kind": inc.order_kind,
                "order_id": inc.order_id,
                "courier_id": inc.courier_id,
                "incident_type": inc.incident_type,
                "detail": inc.detail,
                "reported_by_phone": inc.reported_by_phone,
                "status": inc.status,
                "created_at": inc.created_at,
            }
            for inc in incidents
        ],
    }


@router.post("/admin/logistics/pickups/{pickup_id}/assign")
def admin_assign_pickup(pickup_id: int, data: AssignCourierIn, db: DB, _admin: CurrentSuperAdmin):
    _require_flag("feature_logistics_admin", "panel admin logística")
    p = service.assign_pickup_courier(db, pickup_id, data.courier_id, admin_user_id=None)
    return {"ok": True, "pickup_id": p.id, "courier_id": p.courier_id, "status": p.status}


@router.post("/admin/logistics/deliveries/{delivery_id}/assign")
def admin_assign_delivery(delivery_id: int, data: AssignCourierIn, db: DB, _admin: CurrentSuperAdmin):
    _require_flag("feature_logistics_admin", "panel admin logística")
    d = service.assign_delivery_courier(db, delivery_id, data.courier_id, admin_user_id=None)
    return {"ok": True, "delivery_id": d.id, "courier_id": d.courier_id, "status": d.status}


@router.patch("/admin/logistics/couriers/{courier_id}")
def admin_update_courier(courier_id: int, data: CourierStatusPatch, db: DB, _admin: CurrentSuperAdmin):
    _require_flag("feature_logistics_admin", "panel admin logística")
    c = service.set_courier_status(
        db,
        courier_id,
        status=data.status,
        admin_user_id=None,
        notes=data.notes,
        unblock=data.unblock,
    )
    return {"ok": True, "id": c.id, "status": c.status, "blocked_until": c.blocked_until}


@router.post("/admin/logistics/partners", status_code=201)
def admin_create_partner(data: PartnerCreateIn, db: DB, _admin: CurrentSuperAdmin):
    _require_flag("feature_logistics_admin", "panel admin logística")
    first_tenant = db.scalar(select(Tenant).order_by(Tenant.id))
    c = partners_svc.create_partner(db, data, tenant_id=first_tenant.id if first_tenant else None)
    return partners_svc.serialize_partner(c)


@router.patch("/admin/logistics/partners/{partner_id}")
def admin_update_partner(partner_id: int, data: PartnerUpdateIn, db: DB, _admin: CurrentSuperAdmin):
    _require_flag("feature_logistics_admin", "panel admin logística")
    c = partners_svc.update_partner(db, partner_id, data)
    return partners_svc.serialize_partner(c)


@router.post("/admin/logistics/incidents", status_code=201)
def admin_create_incident(data: IncidentCreateIn, db: DB, _admin: CurrentSuperAdmin):
    _require_flag("feature_logistics_admin", "panel admin logística")
    inc = LogisticsIncident(
        order_kind=data.order_kind,
        order_id=data.order_id,
        courier_id=data.courier_id,
        incident_type=data.incident_type,
        detail=data.detail.strip(),
        reported_by_phone=data.reported_by_phone.strip(),
    )
    db.add(inc)
    db.commit()
    db.refresh(inc)
    return {"id": inc.id, "status": inc.status, "incident_type": inc.incident_type}


@router.patch("/admin/logistics/incidents/{incident_id}")
def admin_patch_incident(incident_id: int, data: IncidentPatchIn, db: DB, _admin: CurrentSuperAdmin):
    _require_flag("feature_logistics_admin", "panel admin logística")
    inc = db.get(LogisticsIncident, incident_id)
    if inc is None:
        raise HTTPException(404, "Incidente no encontrado")
    inc.status = data.status
    db.commit()
    return {"ok": True, "id": inc.id, "status": inc.status}


@router.post("/admin/logistics/demo-60s")
def admin_run_demo_60s(db: DB, _admin: CurrentSuperAdmin):
    _require_flag("feature_logistics_admin", "panel admin logística")
    tenant = db.scalar(select(Tenant).where(Tenant.status == "active").order_by(Tenant.id))
    if tenant is None:
        raise HTTPException(404, "No hay paquetería activa para ejecutar la demo")
    return service.run_demo_60s(db, tenant, admin_user_id=None)
