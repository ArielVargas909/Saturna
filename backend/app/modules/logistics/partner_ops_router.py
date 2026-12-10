"""Panel operativo exclusivo para Paquetería Aliada (owner / operator).

RBAC ESTRICTO:
- Ve SOLO sus propios paquetes recibidos y pendientes de retiro, con contenido declarado, peso y comprador.
- Ve SOLO los repartidores asignados a SUS paquetes (nombre, foto vehículo/CI ref, teléfono, vehículo, promedio).
- Escanea el QR de ingreso a paquetería (muestra datos del comprador automáticamente y dispara el aviso existente).
- NUNCA expone comisiones de la plataforma, precios de otras aliadas ni desglose de lo que pagan vendedor o cliente.
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.deps import DB, CurrentTenant, CurrentUser
from app.core.timeutil import to_local
from app.models import Package
from app.modules.logistics import intake_qr
from app.modules.logistics import service as log_svc
from app.modules.logistics.models import Courier, Delivery, DeliveryRequest, Pickup, PickupRequest

router = APIRouter(prefix="/partner-ops", tags=["partner-ops"])


def _require_partner_ops_flag() -> None:
    if not get_settings().feature_partner_ops_panel:
        raise HTTPException(404, "Panel operativo de paquetería desactivado por configuración")


class IntakeScanIn(BaseModel):
    token: str = Field(min_length=6, max_length=200)


class IntakeIssueIn(BaseModel):
    pickup_id: int | None = None


def _courier_check(c: Courier | None) -> dict | None:
    """Datos del repartidor para que la paquetería confirme que es quien dice ser antes de entregarle algo."""
    if c is None:
        return None
    docs = {d.doc_type for d in c.documents}
    return {
        "nombre": c.name,
        "telefono": c.phone,
        "vehiculo": c.vehicle_type,
        "estado": c.status,
        "aprobado": c.status == "activo",
        "documentos": sorted(docs),
        "documentos_completos": {"ci", "rejap", "vehiculo"} <= docs,
        "calificacion": round(c.avg_rating or 0, 1),
        "calificaciones": c.rating_count,
    }


@router.post("/intake-qr/issue")
def partner_issue_intake_qr(data: IntakeIssueIn, db: DB, tenant: CurrentTenant, user: CurrentUser):
    """La paquetería genera el QR de ingreso cuando llega el repartidor; él lo escanea desde su portal."""
    _require_partner_ops_flag()
    return intake_qr.issue_center_qr(db, tenant, user, data.pickup_id)


@router.post("/intake-qr/scan")
def partner_scan_intake_qr(data: IntakeScanIn, db: DB, tenant: CurrentTenant, user: CurrentUser):
    _require_partner_ops_flag()
    return intake_qr.scan_intake_qr(db, tenant, user, data.token)


@router.get("/overview")
def partner_ops_overview(db: DB, tenant: CurrentTenant, _user: CurrentUser):
    """Vista operativa de la paquetería aliada: CERO datos financieros ni de otras paqueterías."""
    _require_partner_ops_flag()

    # Paquetes propios de esta paquetería
    packages = db.scalars(
        select(Package).where(Package.tenant_id == tenant.id).order_by(Package.id.desc()).limit(100)
    ).all()
    pkg_ids = [p.id for p in packages]

    # Recojos dirigidos a esta paquetería (por tenant_id o coincidencia de nombre)
    pickups = db.scalars(
        select(Pickup)
        .join(PickupRequest, PickupRequest.id == Pickup.request_id)
        .options(
            selectinload(Pickup.request).selectinload(PickupRequest.items),
            selectinload(Pickup.courier).selectinload(Courier.documents),
        )
        .where(
            or_(
                PickupRequest.tenant_id == tenant.id,
                PickupRequest.destination_center_name == tenant.name,
            )
        )
        .order_by(Pickup.id.desc())
        .limit(80)
    ).all()

    # Entregas a domicilio vinculadas a paquetes propios de esta paquetería
    deliveries = (
        db.scalars(
            select(Delivery)
            .join(DeliveryRequest, DeliveryRequest.id == Delivery.request_id)
            .options(selectinload(Delivery.request), selectinload(Delivery.courier).selectinload(Courier.documents))
            .where(or_(DeliveryRequest.tenant_id == tenant.id, Delivery.package_id.in_(pkg_ids or [-1])))
            .order_by(Delivery.id.desc())
            .limit(80)
        ).all()
        if True
        else []
    )

    # Repartidores asignados EXCLUSIVAMENTE a paquetes de esta paquetería
    assigned_couriers_map: dict[int, dict] = {}
    for order in (*pickups, *deliveries):
        c = order.courier
        if c is None or c.id in assigned_couriers_map:
            continue
        photo_doc = next((d.media_ref for d in c.documents if d.doc_type == "vehiculo"), "")
        assigned_couriers_map[c.id] = {
            "id": c.id,
            "name": c.name,
            "phone": c.phone,
            "vehicle_type": c.vehicle_type,
            "photo_ref": photo_doc,
            "avg_rating": c.avg_rating,
            "rating_count": c.rating_count,
        }

    return {
        "paqueteria": {"id": tenant.id, "name": tenant.name, "zone": tenant.zone},
        "paquetes_propios": [
            {
                "id": p.id,
                "code": p.code,
                "state": p.state,
                "buyer_name": p.buyer_name,
                "buyer_phone": p.buyer_phone,
                "sender": p.sender,
                "declared_content": p.description,
                "received_at": p.received_at,
                "custody_deadline": p.custody_deadline,
                "shelf_location": p.shelf_location,
            }
            for p in packages
        ],
        "recojos_entrantes": [
            {
                "id": pk.id,
                "code": pk.request.code,
                "status": pk.status,
                "buyer_name": pk.request.buyer_name,
                "buyer_phone": pk.request.buyer_phone,
                "declared_content": pk.request.declared_content or pk.request.package_description,
                "weight_kg": pk.request.weight_kg,
                "num_items": pk.request.num_items,
                "seller_name": pk.request.seller_name,
                "intake_qr_validated": pk.intake_qr_validated_at is not None,
                "courier_name": pk.courier.name if pk.courier else None,
                # Fecha y hora exacta pedida por el vendedor (hora de Bolivia)
                "programado_para": (
                    to_local(pk.request.scheduled_at).strftime("%d/%m/%Y %H:%M") if pk.request.scheduled_at else None
                ),
                # Antifraude: lo que la paquetería revisa antes de recibir el paquete
                "verificacion": {
                    "vendedor": log_svc.seller_trust(db, pk.request.seller_id, pk.request.seller_phone),
                    "repartidor": _courier_check(pk.courier),
                    "tomado_por": pk.claimed_via or None,
                    "como_se_confirma": (
                        "El paquete solo queda ingresado cuando TÚ generas el QR de ingreso y el repartidor asignado "
                        "lo escanea aquí. Un QR de otra paquetería o de otro repartidor se rechaza."
                    ),
                },
                "paquetes_detalle": [
                    {
                        "buyer_name": it.buyer_name,
                        "buyer_phone": it.buyer_phone,
                        "buyer_zone": it.buyer_zone,
                        "declared_content": it.declared_content,
                        "package_id": it.package_id,
                    }
                    for it in pk.request.items
                ],
                "created_at": pk.created_at,
            }
            for pk in pickups
        ],
        "entregas_salientes": [
            {
                "id": d.id,
                "code": d.request.code,
                "package_id": d.package_id,
                "status": d.status,
                "buyer_name": d.request.buyer_name,
                "delivery_zone": d.request.delivery_zone,
                "courier_name": d.courier.name if d.courier else None,
                "validation_method": d.validation_method,
                "programado_para": (
                    to_local(d.request.scheduled_at).strftime("%d/%m/%Y %H:%M") if d.request.scheduled_at else None
                ),
                "verificacion": {"repartidor": _courier_check(d.courier), "tomado_por": d.claimed_via or None},
                "created_at": d.created_at,
            }
            for d in deliveries
        ],
        "repartidores_asignados": list(assigned_couriers_map.values()),
    }
