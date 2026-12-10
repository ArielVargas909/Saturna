"""Portal web ligero para Repartidor (sin app nativa, acceso por teléfono + código OTP WhatsApp).

RBAC ESTRICTO:
- Ve solo SUS pedidos asignados.
- Ve dirección y teléfono del vendedor/cliente SOLO mientras el pedido está activo; al completarse se ocultan.
- Ve su historial y sus propias ganancias por pedido (`tarifa_repartidor_bs`).
- NUNCA ve comisiones de la plataforma, tarifas de paqueterías ni pedidos de otros repartidores.
"""
import secrets
from datetime import timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.deps import DB
from app.core.phone import normalize_phone
from app.core.ratelimit import check_rate
from app.core.timeutil import utcnow
from app.modules.logistics import intake_qr, qr_delivery, service
from app.modules.logistics.models import Courier, Delivery, Pickup
from app.modules.logistics.rbac_models import CourierAccessCode
from app.modules.logistics.superadmin_auth import CurrentCourier, create_courier_token
from app.modules.notifications import whatsapp
from app.modules.qr import service as qr_service

router = APIRouter(prefix="/courier-portal", tags=["courier-portal"])
MAX_OTP_ATTEMPTS = 5


def _require_courier_portal_flag() -> None:
    if not get_settings().feature_courier_portal:
        raise HTTPException(404, "Portal de repartidor desactivado por configuración")


class CourierOTPRequestIn(BaseModel):
    phone: str = Field(min_length=7, max_length=25)


class CourierOTPVerifyIn(BaseModel):
    phone: str = Field(min_length=7, max_length=25)
    code: str = Field(min_length=6, max_length=6)


class CourierValidateQRIn(BaseModel):
    delivery_id: int
    token: str = Field(min_length=4, max_length=200)


class CourierValidatePINIn(BaseModel):
    delivery_id: int
    pin: str = Field(min_length=6, max_length=6)


class CourierEvidenceIn(BaseModel):
    order_kind: str = Field(pattern="^(pickup|delivery)$")
    order_id: int
    stage: str
    media_ref: str = Field(min_length=2, max_length=300)
    caption: str = Field(default="", max_length=240)


@router.post("/auth/request-code")
def request_courier_code(data: CourierOTPRequestIn, db: DB):
    _require_courier_portal_flag()
    try:
        phone = normalize_phone(data.phone)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    check_rate(f"otp-req:{phone}", 5, 600)  # máx. 5 códigos cada 10 minutos por número
    courier = db.scalar(select(Courier).where(Courier.phone == phone))
    if courier is None:
        raise HTTPException(404, "Número no registrado como repartidor")

    now = utcnow()
    db.execute(
        update(CourierAccessCode)
        .where(
            CourierAccessCode.courier_id == courier.id,
            CourierAccessCode.used_at.is_(None),
            CourierAccessCode.expires_at > now,
        )
        .values(expires_at=now)
    )
    otp = f"{secrets.randbelow(1_000_000):06d}"
    db.add(
        CourierAccessCode(
            courier_id=courier.id,
            code_hash=qr_service.hash_token(f"otp:{courier.id}:{otp}"),
            expires_at=now + timedelta(minutes=10),
        )
    )
    db.commit()
    whatsapp.send_text(
        courier.phone,
        f"Tu código de acceso al portal Saturna Repartidor es: {otp} (válido por 10 minutos).",
    )
    out = {"ok": True, "mensaje": "Enviamos tu código de acceso de 6 dígitos por WhatsApp."}
    # Solo se muestra el código en pantalla si WhatsApp está en modo simulado (sin token real). Antes también
    # se mostraba si ENVIRONMENT no era "production", lo que permitía entrar como cualquier repartidor.
    if whatsapp.is_mock():
        out["demo_code"] = otp
    return out


@router.post("/auth/verify-code")
def verify_courier_code(data: CourierOTPVerifyIn, db: DB):
    _require_courier_portal_flag()
    try:
        phone = normalize_phone(data.phone)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    check_rate(f"otp-ver:{phone}", 10, 600)
    courier = db.scalar(select(Courier).where(Courier.phone == phone))
    if courier is None:
        raise HTTPException(401, "Credenciales inválidas")

    now = utcnow()
    code_hash = qr_service.hash_token(f"otp:{courier.id}:{data.code.strip()}")
    row = db.scalar(
        select(CourierAccessCode).where(
            CourierAccessCode.courier_id == courier.id,
            CourierAccessCode.code_hash == code_hash,
            CourierAccessCode.used_at.is_(None),
            CourierAccessCode.expires_at > now,
        )
    )
    if row is None:
        # Antifraude: al 5º intento fallido se anula el código vigente y hay que pedir otro
        active = db.scalars(
            select(CourierAccessCode).where(
                CourierAccessCode.courier_id == courier.id,
                CourierAccessCode.used_at.is_(None),
                CourierAccessCode.expires_at > now,
            )
        ).all()
        locked = False
        for code_row in active:
            code_row.failed_attempts = int(code_row.failed_attempts or 0) + 1
            if code_row.failed_attempts >= MAX_OTP_ATTEMPTS:
                code_row.expires_at = now
                locked = True
        db.commit()
        if locked:
            raise HTTPException(429, "Demasiados intentos. Pide un código nuevo.")
        raise HTTPException(401, "Código inválido o expirado")
    row.used_at = now
    db.commit()
    return {
        "access_token": create_courier_token(courier.id),
        "token_type": "bearer",
        "role": "courier",
        "courier": {
            "id": courier.id,
            "name": courier.name,
            "phone": courier.phone,
            "vehicle_type": courier.vehicle_type,
            "status": courier.status,
            "avg_rating": courier.avg_rating,
        },
    }


@router.get("/dashboard")
def courier_dashboard(db: DB, courier: CurrentCourier):
    """Devuelve solo los pedidos del repartidor autenticado, ocultando contactos al finalizar, y sus ganancias."""
    _require_courier_portal_flag()
    orders = service.get_courier_orders(db, courier.phone)
    pickups = db.scalars(
        select(Pickup).options(selectinload(Pickup.request)).where(Pickup.courier_id == courier.id)
    ).all()
    deliveries = db.scalars(
        select(Delivery).options(selectinload(Delivery.request)).where(Delivery.courier_id == courier.id)
    ).all()

    completed_pickup_bs = sum(
        float(p.request.courier_fee_bs)
        for p in pickups
        if p.status in ("entregado_en_paqueteria", "notificado_al_comprador", "entregado_al_comprador")
    )
    completed_delivery_bs = sum(
        float(d.request.courier_fee_bs) for d in deliveries if d.status == "entregado"
    )
    return {
        "repartidor": {
            "id": courier.id,
            "name": courier.name,
            "phone": courier.phone,
            "vehicle_type": courier.vehicle_type,
            "zones": courier.zones,
            "status": courier.status,
            "avg_rating": courier.avg_rating,
            "rating_count": courier.rating_count,
            "blocked_until": courier.blocked_until,
        },
        "ganancias": {
            "recojos_completados_bs": round(completed_pickup_bs, 2),
            "entregas_completadas_bs": round(completed_delivery_bs, 2),
            "total_ganado_bs": round(completed_pickup_bs + completed_delivery_bs, 2),
        },
        "cobros": service.payments_summary(db, courier_id=courier.id),
        "saldo": service.courier_balance(db, courier.id),
        "qr_cobro_url": get_settings().payment_qr_url,
        "modo_cobro": get_settings().billing_mode,
        "recojos": orders["recojos"],
        "entregas": orders["entregas"],
    }


@router.post("/evidence")
def courier_submit_evidence(data: CourierEvidenceIn, db: DB, courier: CurrentCourier):
    _require_courier_portal_flag()
    return service.record_transfer_evidence(
        db,
        order_kind=data.order_kind,
        order_id=data.order_id,
        courier_phone=courier.phone,
        stage=data.stage,
        media_ref=data.media_ref,
        caption=data.caption,
    )


class CourierScanIn(BaseModel):
    token: str = Field(min_length=6, max_length=200)
    metodo_pago: str = Field(default="", max_length=16)
    # GPS del celular del repartidor al escanear (opcional): se compara con el punto esperado (antifraude)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


@router.get("/payment-qr")
def courier_payment_qr(courier: CurrentCourier, monto: float = 0.0, concepto: str = ""):
    """QR de cobro que muestra el repartidor: el del banco de Saturna (PAYMENT_QR_URL) o uno genérico de demostración."""
    _require_courier_portal_flag()
    url = get_settings().payment_qr_url
    if url:
        return {"generico": False, "imagen": url, "monto_bs": round(monto, 2)}
    concept = "".join(ch for ch in concepto if ch.isalnum() or ch in "- ")[:40] or "Saturna"
    payload = f"SATURNA-PAGO|BOB|{monto:.2f}|{concept}|repartidor {courier.id}"
    return {
        "generico": True,
        "imagen": qr_service.qr_data_uri(payload),
        "monto_bs": round(monto, 2),
        "nota": "QR de demostración de Saturna (configura PAYMENT_QR_URL con el QR de tu banco para cobros reales).",
    }


@router.post("/scan")
def courier_scan_qr(data: CourierScanIn, db: DB, courier: CurrentCourier):
    """Escanea el QR del vendedor (recojo), el que genera la paquetería (ingreso) o el del cliente (entrega)."""
    _require_courier_portal_flag()
    return intake_qr.courier_scan(db, courier, data.token, data.metodo_pago, lat=data.lat, lng=data.lng)


@router.get("/offers")
def courier_offers(db: DB, courier: CurrentCourier):
    """Pedidos disponibles para tomar (el primero que acepta se lo lleva)."""
    _require_courier_portal_flag()
    return service.list_offers(db, courier)


@router.post("/offers/{kind}/{order_id}/take")
def courier_take_offer(kind: str, order_id: int, db: DB, courier: CurrentCourier):
    _require_courier_portal_flag()
    if kind == "recojo":
        pk = service.claim_pickup(db, order_id, courier)
        return {"ok": True, "tipo": "recojo", "id": pk.id, "codigo": pk.request.code,
                "mensaje": f"¡Es tuyo! Recojo {pk.request.code}. Te mandamos los datos por WhatsApp."}
    if kind == "entrega":
        dl = service.claim_delivery(db, order_id, courier)
        return {"ok": True, "tipo": "entrega", "id": dl.id, "codigo": dl.request.code,
                "mensaje": f"¡Es tuya! Entrega {dl.request.code}. Te mandamos los datos por WhatsApp."}
    raise HTTPException(404, "Tipo de pedido inválido")


@router.post("/deliveries/validate-qr")
def courier_validate_qr(data: CourierValidateQRIn, db: DB, courier: CurrentCourier):
    _require_courier_portal_flag()
    res = qr_delivery.validate_qr_for_delivery(
        db,
        delivery_id=data.delivery_id,
        courier_phone=courier.phone,
        token=data.token,
    )
    if not res.get("ok"):
        raise HTTPException(409, res.get("error", "QR inválido"))
    # RBAC: el repartidor no recibe el campo de comisión de plataforma
    res.pop("comision_plataforma_bs", None)
    return res


@router.post("/deliveries/validate-pin")
def courier_validate_pin(data: CourierValidatePINIn, db: DB, courier: CurrentCourier):
    _require_courier_portal_flag()
    res = qr_delivery.validate_pin_for_delivery(
        db,
        delivery_id=data.delivery_id,
        courier_phone=courier.phone,
        pin=data.pin,
    )
    if not res.get("ok"):
        raise HTTPException(409, res.get("error", "PIN inválido"))
    res.pop("comision_plataforma_bs", None)
    return res
