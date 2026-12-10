"""Panel y API exclusivos del Super Usuario (login separado + 2FA, informes CSV/PDF, comisiones y control total).

RBAC estricto: ningún token de paquetería (owner/operator) ni de repartidor puede acceder a estas rutas.
"""
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.deps import DB
from app.models import Tenant
from app.modules.logistics import credits, economics, reports, service
from app.modules.logistics import partners as partners_svc
from app.modules.logistics.models import (
    Courier,
    Delivery,
    LogisticsIncident,
    Pickup,
    PickupRequest,
    PlatformCommission,
    Seller,
    TransferEvidence,
)
from app.modules.logistics.rbac_models import QREvent
from app.modules.logistics.schemas import (
    AssignCourierIn,
    CourierStatusPatch,
    IncidentCreateIn,
    IncidentPatchIn,
    PartnerCreateIn,
    PartnerUpdateIn,
)
from app.modules.logistics.superadmin_auth import (
    CurrentSuperAdmin,
    authenticate_superadmin,
    create_superadmin_token,
    totp_provisioning_uri,
)

router = APIRouter(prefix="/superadmin", tags=["superadmin"])


def _require_superadmin_flag() -> None:
    if not get_settings().feature_superadmin_panel:
        raise HTTPException(404, "Panel de Super Usuario desactivado por configuración")


class SuperAdminLoginIn(BaseModel):
    email: str = Field(min_length=4, max_length=160)
    password: str = Field(min_length=6, max_length=128)
    totp_code: str = Field(default="", max_length=12)


@router.post("/auth/login")
def superadmin_login(data: SuperAdminLoginIn, db: DB):
    _require_superadmin_flag()
    admin = authenticate_superadmin(db, data.email, data.password, data.totp_code)
    token = create_superadmin_token(admin.id)
    return {
        "access_token": token,
        "token_type": "bearer",
        "role": "super_admin",
        "admin": {"id": admin.id, "email": admin.email, "name": admin.name, "totp_enabled": admin.totp_enabled},
    }


@router.get("/auth/me")
def superadmin_me(admin: CurrentSuperAdmin):
    _require_superadmin_flag()
    return {
        "id": admin.id,
        "email": admin.email,
        "name": admin.name,
        "role": "super_admin",
        "totp_enabled": admin.totp_enabled,
        "otpauth_uri": totp_provisioning_uri(admin.email, admin.totp_secret),
    }


@router.get("/overview")
def superadmin_overview(db: DB, _admin: CurrentSuperAdmin):
    _require_superadmin_flag()
    pickups = db.scalars(
        select(Pickup)
        .options(
            selectinload(Pickup.request).selectinload(PickupRequest.items),
            selectinload(Pickup.courier),
        )
        .order_by(Pickup.id.desc())
        .limit(120)
    ).all()
    deliveries = db.scalars(
        select(Delivery)
        .options(selectinload(Delivery.request), selectinload(Delivery.courier))
        .order_by(Delivery.id.desc())
        .limit(120)
    ).all()
    ev_rows = db.scalars(select(TransferEvidence)).all()
    ev_counts: dict[tuple[str, int], int] = {}
    for ev in ev_rows:
        k = (ev.order_kind, ev.order_id)
        ev_counts[k] = ev_counts.get(k, 0) + 1

    couriers = db.scalars(
        select(Courier).options(selectinload(Courier.documents)).order_by(Courier.id.desc())
    ).all()
    commissions = db.scalars(select(PlatformCommission).order_by(PlatformCommission.id.desc()).limit(250)).all()
    incidents = db.scalars(select(LogisticsIncident).order_by(LogisticsIncident.id.desc()).limit(100)).all()
    qr_events = db.scalars(select(QREvent).order_by(QREvent.id.desc()).limit(100)).all()
    partners = partners_svc.list_partners(db, active_only=False)
    sellers_count = len(db.scalars(select(Seller.id)).all())

    transit_alerts = [
        {
            "pickup_id": p.id,
            "code": p.request.code,
            "courier_name": p.courier.name if p.courier else None,
            "destination": p.request.destination_center_name,
            "status": p.status,
            "picked_up_at": p.picked_up_at,
        }
        for p in pickups
        if p.status in ("recogido", "en_transito_a_paqueteria") and p.intake_qr_validated_at is None
    ]

    return {
        "summary": {
            "pickups_total": len(pickups),
            "deliveries_total": len(deliveries),
            "couriers_active": sum(1 for c in couriers if c.status == "activo"),
            "couriers_pending": sum(1 for c in couriers if c.status == "pendiente_verificacion"),
            "partners_active": sum(1 for p in partners if p.active),
            "sellers_total": sellers_count,
            "open_incidents": sum(1 for i in incidents if i.status == "abierto"),
            "transit_alerts": len(transit_alerts),
            "total_commission_bs": round(sum(float(c.commission_bs) for c in commissions), 2),
            "billing_mode": "prepago" if credits.prepaid_mode() else "comision",
            "credit_sales_bs": round(sum(float(v["comprado_bs"]) for v in credits.all_balances(db)), 2),
        },
        "transit_alerts": transit_alerts,
        "cobros": service.payments_summary(db),
        "pickups": [
            {
                "id": p.id,
                "code": p.request.code,
                "status": p.status,
                "seller_name": p.request.seller_name,
                "seller_phone": p.request.seller_phone,
                "buyer_name": p.request.buyer_name,
                "buyer_phone": p.request.buyer_phone,
                "declared_content": p.request.declared_content or p.request.package_description,
                "paquetes_detalle": [
                    {
                        "buyer_name": it.buyer_name,
                        "buyer_phone": it.buyer_phone,
                        "buyer_zone": it.buyer_zone,
                        "declared_content": it.declared_content,
                        "package_id": it.package_id,
                    }
                    for it in p.request.items
                ],
                "pickup_address": p.request.pickup_address,
                "pickup_zone": p.request.pickup_zone,
                "num_items": p.request.num_items,
                "weight_kg": p.request.weight_kg,
                "destination_center_name": p.request.destination_center_name,
                "courier_id": p.courier_id,
                "courier_name": p.courier.name if p.courier else None,
                "intake_qr_validated": p.intake_qr_validated_at is not None,
                "courier_fee_bs": float(p.request.courier_fee_bs),
                "center_fee_bs": float(p.request.center_fee_bs),
                "platform_commission_bs": float(p.request.platform_commission_bs),
                "total_bs": float(p.request.total_bs),
                "evidence_count": ev_counts.get(("pickup", p.id), 0),
                "created_at": p.created_at,
            }
            for p in pickups
        ],
        "deliveries": [
            {
                "id": d.id,
                "code": d.request.code,
                "package_id": d.package_id,
                "status": d.status,
                "buyer_name": d.request.buyer_name,
                "buyer_phone": d.request.buyer_phone,
                "delivery_address": d.request.delivery_address,
                "delivery_zone": d.request.delivery_zone,
                "vehicle_type": d.request.vehicle_type,
                "courier_id": d.courier_id,
                "courier_name": d.courier.name if d.courier else None,
                "validation_method": d.validation_method,
                "qr_validated_at": d.qr_validated_at,
                "qr_validated_by_phone": d.qr_validated_by_phone,
                "courier_fee_bs": float(d.request.courier_fee_bs),
                "center_fee_bs": float(d.request.center_fee_bs),
                "platform_commission_bs": float(d.request.platform_commission_bs),
                "total_bs": float(d.request.total_bs),
                "evidence_count": ev_counts.get(("delivery", d.id), 0),
                "created_at": d.created_at,
            }
            for d in deliveries
        ],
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
                    {"id": doc.id, "doc_type": doc.doc_type, "media_ref": doc.media_ref, "verified": doc.verified}
                    for doc in c.documents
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
        "qr_events": [
            {
                "id": q.id,
                "order_kind": q.order_kind,
                "order_id": q.order_id,
                "package_id": q.package_id,
                "qr_type": q.qr_type,
                "scanned_by_role": q.scanned_by_role,
                "scanned_by_phone": q.scanned_by_phone,
                "result": q.result,
                "reason": q.reason,
                "created_at": q.created_at,
            }
            for q in qr_events
        ],
    }


@router.get("/reports")
def superadmin_report(
    db: DB,
    _admin: CurrentSuperAdmin,
    period: str = Query("diario", pattern="^(diario|semanal|mensual|anual)$"),
):
    _require_superadmin_flag()
    return reports.build_economic_report(db, period=period)


@router.get("/economics")
def superadmin_economics(
    db: DB,
    _admin: CurrentSuperAdmin,
    recojos_mes: int = Query(300, ge=0, le=100000),
    paquetes_por_recojo: float = Query(2.0, ge=1, le=50),
    porcentaje_entrega: float = Query(0.3, ge=0, le=1),
    suscripciones_basico: int = Query(0, ge=0, le=10000),
    suscripciones_premium: int = Query(0, ge=0, le=10000),
    costo_equipo_bs: float = Query(0.0, ge=0, le=1_000_000),
    modo_cobro: str = Query("", pattern="^(|prepago|comision)$"),
):
    """Viabilidad económica: proyección con los supuestos indicados y resultado real del mes en curso."""
    _require_superadmin_flag()
    return {
        "proyeccion": economics.simulate(
            pickups_per_month=recojos_mes,
            packages_per_pickup=paquetes_por_recojo,
            delivery_share=porcentaje_entrega,
            basic_subscriptions=suscripciones_basico,
            premium_subscriptions=suscripciones_premium,
            team_cost_bs=costo_equipo_bs,
            billing_mode=modo_cobro or None,
        ),
        "mes_actual": economics.actual_month(db),
    }


class SellerCreditsIn(BaseModel):
    creditos: int = Field(ge=-10000, le=10000)
    monto_bs: float = Field(default=0.0, ge=0, le=100000)
    nota: str = Field(default="", max_length=200)


@router.get("/revenue-model")
def superadmin_revenue_model(db: DB, _admin: CurrentSuperAdmin, period: str = Query("mensual")):
    """Qué cobra Saturna, quién paga, a dónde va el dinero y los ingresos reales del periodo."""
    _require_superadmin_flag()
    return reports.revenue_model(db, period)


@router.get("/seller-credits")
def superadmin_seller_credits(db: DB, _admin: CurrentSuperAdmin):
    """Saldo de créditos prepagados de cada vendedor y paquetes a la venta."""
    _require_superadmin_flag()
    return {
        "modo_cobro": get_settings().billing_mode,
        "paquetes": credits.packs(),
        "vendedores": credits.all_balances(db),
    }


@router.post("/sellers/{seller_id}/credits")
def superadmin_add_seller_credits(seller_id: int, data: SellerCreditsIn, db: DB, _admin: CurrentSuperAdmin):
    """Registra una compra de créditos ya pagada por QR (o un ajuste) y avisa al vendedor por WhatsApp."""
    _require_superadmin_flag()
    return credits.grant_purchase(db, seller_id, data.creditos, Decimal(str(data.monto_bs)), data.nota)


@router.get("/reports/export")
def superadmin_report_export(
    db: DB,
    _admin: CurrentSuperAdmin,
    period: str = Query("diario", pattern="^(diario|semanal|mensual|anual)$"),
    fmt: str = Query("csv", pattern="^(csv|pdf)$"),
):
    _require_superadmin_flag()
    data = reports.build_economic_report(db, period=period)
    if fmt == "pdf":
        pdf_bytes = reports.report_to_pdf(data)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="saturna-informe-{period}.pdf"'},
        )
    csv_bytes = reports.report_to_csv(data)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="saturna-informe-{period}.csv"'},
    )


@router.post("/pickups/{pickup_id}/assign")
def superadmin_assign_pickup(pickup_id: int, data: AssignCourierIn, db: DB, _admin: CurrentSuperAdmin):
    _require_superadmin_flag()
    p = service.assign_pickup_courier(db, pickup_id, data.courier_id, admin_user_id=None)
    return {"ok": True, "pickup_id": p.id, "courier_id": p.courier_id, "status": p.status}


@router.post("/deliveries/{delivery_id}/assign")
def superadmin_assign_delivery(delivery_id: int, data: AssignCourierIn, db: DB, _admin: CurrentSuperAdmin):
    _require_superadmin_flag()
    d = service.assign_delivery_courier(db, delivery_id, data.courier_id, admin_user_id=None)
    return {"ok": True, "delivery_id": d.id, "courier_id": d.courier_id, "status": d.status}


class SettlementIn(BaseModel):
    amount_bs: Decimal = Field(description="> 0: el repartidor pagó su deuda; < 0: Saturna le pagó al repartidor")
    method: str = Field(default="qr", max_length=16)
    note: str = Field(default="", max_length=200)


@router.get("/courier-balances")
def superadmin_courier_balances(db: DB, _admin: CurrentSuperAdmin):
    """Liquidación: cuánto debe cada repartidor (comisiones cobradas en efectivo) o cuánto le debe Saturna (QR)."""
    _require_superadmin_flag()
    return {"limite_bs": get_settings().courier_debt_limit_bs, "repartidores": service.courier_balances(db)}


@router.post("/couriers/{courier_id}/settlements", status_code=201)
def superadmin_register_settlement(courier_id: int, data: SettlementIn, db: DB, _admin: CurrentSuperAdmin):
    _require_superadmin_flag()
    return service.register_settlement(db, courier_id, data.amount_bs, data.method, data.note)


@router.patch("/couriers/{courier_id}")
def superadmin_update_courier(courier_id: int, data: CourierStatusPatch, db: DB, _admin: CurrentSuperAdmin):
    _require_superadmin_flag()
    c = service.set_courier_status(
        db,
        courier_id,
        status=data.status,
        admin_user_id=None,
        notes=data.notes,
        unblock=data.unblock,
    )
    return {"ok": True, "id": c.id, "status": c.status, "blocked_until": c.blocked_until}


@router.post("/partners", status_code=201)
def superadmin_create_partner(data: PartnerCreateIn, db: DB, _admin: CurrentSuperAdmin):
    _require_superadmin_flag()
    first_tenant = db.scalar(select(Tenant).order_by(Tenant.id))
    c = partners_svc.create_partner(db, data, tenant_id=first_tenant.id if first_tenant else None)
    return partners_svc.serialize_partner(c)


@router.patch("/partners/{partner_id}")
def superadmin_update_partner(partner_id: int, data: PartnerUpdateIn, db: DB, _admin: CurrentSuperAdmin):
    _require_superadmin_flag()
    c = partners_svc.update_partner(db, partner_id, data)
    return partners_svc.serialize_partner(c)


@router.post("/incidents", status_code=201)
def superadmin_create_incident(data: IncidentCreateIn, db: DB, _admin: CurrentSuperAdmin):
    _require_superadmin_flag()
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


@router.patch("/incidents/{incident_id}")
def superadmin_patch_incident(incident_id: int, data: IncidentPatchIn, db: DB, _admin: CurrentSuperAdmin):
    _require_superadmin_flag()
    inc = db.get(LogisticsIncident, incident_id)
    if inc is None:
        raise HTTPException(404, "Incidente no encontrado")
    inc.status = data.status
    db.commit()
    return {"ok": True, "id": inc.id, "status": inc.status}


@router.post("/demo-60s")
def superadmin_demo_60s(db: DB, _admin: CurrentSuperAdmin):
    _require_superadmin_flag()
    tenant = db.scalar(select(Tenant).where(Tenant.status == "active").order_by(Tenant.id))
    if tenant is None:
        raise HTTPException(404, "No hay una paquetería activa registrada para ejecutar la demo")
    return service.run_demo_60s(db, tenant, admin_user_id=None)
