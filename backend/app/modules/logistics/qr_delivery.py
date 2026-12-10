"""Validación por QR de uso único y PIN de respaldo (6 dígitos) para entregas a domicilio (Módulo 4).

Reutiliza de forma aditiva la tabla `qr_tokens` existente sin modificar su esquema ni el flujo
de entrega en mostrador: si un QR se valida por repartidor queda invalidado también en ventanilla.
"""
import secrets
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.phone import normalize_phone
from app.core.timeutil import to_local, utcnow
from app.models import Package, QRToken
from app.modules.logistics import intake_qr
from app.modules.logistics.models import (
    Courier,
    Delivery,
    DeliveryRequest,
    LogisticsIncident,
    Pickup,
    PinToken,
    PlatformCommission,
)
from app.modules.logistics.pricing import commission_delivery_bs
from app.modules.notifications import whatsapp
from app.modules.packages import service as pkgs
from app.modules.qr import service as qr_service

PIN_TTL_MINUTES = 30


MAX_PIN_ATTEMPTS = 5


def _pin_hash(delivery_id: int, pin: str) -> str:
    return qr_service.hash_token(f"pin:{delivery_id}:{pin.strip()}")


def _log_incident(
    db: Session,
    *,
    tenant_id: int | None,
    delivery_id: int,
    courier_id: int | None,
    incident_type: str,
    detail: str,
    reported_by_phone: str,
) -> None:
    db.add(
        LogisticsIncident(
            tenant_id=tenant_id,
            order_kind="delivery",
            order_id=delivery_id,
            courier_id=courier_id,
            incident_type=incident_type,
            detail=detail,
            reported_by_phone=reported_by_phone,
        )
    )
    db.commit()


def _record_delivery_commission(db: Session, delivery: Delivery, req: DeliveryRequest) -> PlatformCommission:
    existing = db.scalar(
        select(PlatformCommission).where(
            PlatformCommission.order_kind == "entrega",
            PlatformCommission.order_id == delivery.id,
        )
    )
    if existing is not None:
        return existing
    comm = PlatformCommission(
        tenant_id=req.tenant_id,
        order_kind="entrega",
        order_id=delivery.id,
        package_id=delivery.package_id,
        order_code=req.code,
        commission_bs=req.platform_commission_bs or commission_delivery_bs(),
        courier_fee_bs=req.courier_fee_bs,
        center_fee_bs=req.center_fee_bs,
    )
    db.add(comm)
    return comm


def _resolve_assigned_delivery(
    db: Session,
    delivery_id: int,
    raw_courier_phone: str,
) -> tuple[Delivery | None, DeliveryRequest | None, Courier | None, str | None]:
    try:
        phone = normalize_phone(raw_courier_phone)
    except ValueError:
        return None, None, None, "Teléfono de repartidor inválido."
    courier = db.scalar(select(Courier).where(Courier.phone == phone))
    if courier is None:
        return None, None, None, "No estás registrado como repartidor."
    delivery = db.get(Delivery, delivery_id)
    if delivery is None:
        return None, None, courier, "No encontré ese pedido de entrega."
    req = db.get(DeliveryRequest, delivery.request_id)
    if delivery.status in ("entregado", "cancelado"):
        return delivery, req, courier, "Este pedido ya fue cerrado."
    if delivery.courier_id != courier.id:
        return delivery, req, courier, "No estás asignado a este pedido; entrega rechazada."
    return delivery, req, courier, None


def validate_qr_for_delivery(
    db: Session,
    *,
    delivery_id: int,
    courier_phone: str,
    token: str,
) -> dict:
    """Valida un QR de uso único escaneado/enviado por el repartidor asignado."""
    delivery, req, courier, err = _resolve_assigned_delivery(db, delivery_id, courier_phone)
    if err is not None:
        if delivery is not None:
            _log_incident(
                db,
                tenant_id=req.tenant_id if req else None,
                delivery_id=delivery.id,
                courier_id=courier.id if courier else None,
                incident_type="qr_invalido",
                detail=err,
                reported_by_phone=courier.phone if courier else courier_phone,
            )
        return {"ok": False, "error": err}

    assert delivery is not None and req is not None and courier is not None
    clean_token = (token or "").strip()
    if not clean_token:
        return {"ok": False, "error": "Envía el código QR escaneado para validar la entrega."}

    qr = db.scalar(select(QRToken).where(QRToken.token_hash == qr_service.hash_token(clean_token)))
    now = utcnow()

    reason: str | None = None
    if qr is None:
        reason = "QR inválido o inexistente."
    elif delivery.package_id is not None and qr.package_id != delivery.package_id:
        reason = "Este QR no corresponde a este pedido."
    elif qr.used_at is not None:
        reason = "Este QR ya fue utilizado anteriormente."
    elif qr.expires_at <= now:
        reason = "Este QR expiró o fue reemplazado."

    if reason is not None:
        intake_qr.log_qr_event(
            db,
            order_kind="delivery",
            order_id=delivery.id,
            package_id=delivery.package_id,
            qr_type="entrega_domicilio",
            scanned_by_role="repartidor",
            scanned_by_id=courier.id,
            scanned_by_phone=courier.phone,
            result="invalido",
            reason=reason,
        )
        _log_incident(
            db,
            tenant_id=req.tenant_id,
            delivery_id=delivery.id,
            courier_id=courier.id,
            incident_type="qr_invalido",
            detail=reason,
            reported_by_phone=courier.phone,
        )
        return {"ok": False, "error": f"{reason} Entrega rechazada."}

    assert qr is not None
    # Invalidación atómica para evitar doble escaneo (repartidor vs mostrador o concurrencia)
    claimed = db.execute(
        update(QRToken)
        .where(QRToken.id == qr.id, QRToken.used_at.is_(None), QRToken.expires_at > now)
        .values(used_at=now)
        .returning(QRToken.id)
    ).first()
    if claimed is None:
        db.rollback()
        _log_incident(
            db,
            tenant_id=req.tenant_id,
            delivery_id=delivery.id,
            courier_id=courier.id,
            incident_type="qr_invalido",
            detail="QR ya utilizado concurrentemente.",
            reported_by_phone=courier.phone,
        )
        return {"ok": False, "error": "Este QR ya fue utilizado. Entrega rechazada."}

    # Si está vinculado a un paquete de paquetería, cerrarlo también
    pkg = db.get(Package, delivery.package_id) if delivery.package_id else None
    if pkg is not None and pkg.state in pkgs.OPEN_STATES:
        pkg.state = "ENTREGADO"
        pkg.delivered_at = now
        pkgs.add_event(
            db,
            pkg.id,
            "ENTREGA_DOMICILIO",
            f"Entrega a domicilio validada con QR por repartidor {courier.name} ({courier.phone}).",
            None,
        )

    delivery.status = "entregado"
    delivery.delivered_at = now
    delivery.qr_token_id = qr.id
    delivery.qr_validated_at = now
    delivery.qr_validated_by_phone = courier.phone
    delivery.validation_method = "qr"
    if delivery.package_id is not None:
        linked_pickup = db.scalar(select(Pickup).where(Pickup.package_id == delivery.package_id))
        if linked_pickup is not None:
            linked_pickup.status = "entregado_al_comprador"
    intake_qr.log_qr_event(
        db,
        order_kind="delivery",
        order_id=delivery.id,
        package_id=delivery.package_id,
        qr_type="entrega_domicilio",
        scanned_by_role="repartidor",
        scanned_by_id=courier.id,
        scanned_by_phone=courier.phone,
        result="valido",
        reason=f"Entrega a domicilio {req.code} validada con QR",
    )
    comm = _record_delivery_commission(db, delivery, req)
    db.commit()

    when_bo = to_local(now).strftime("%d/%m/%Y %H:%M")
    whatsapp.send_text(
        req.buyer_phone,
        f"¡Listo! Confirmamos la entrega a domicilio de tu pedido {req.code} el {when_bo}. "
        "Tu QR de un solo uso quedó invalidado. ¿Cómo calificarías al repartidor del 1 al 5?",
    )
    return {
        "ok": True,
        "mensaje": "Entrega registrada, QR invalidado.",
        "delivery_id": delivery.id,
        "codigo": req.code,
        "estado": delivery.status,
        "metodo_validacion": "qr",
        "validado_en": when_bo,
        "repartidor_telefono": courier.phone,
        "comision_plataforma_bs": float(comm.commission_bs),
    }


def generate_backup_pin(
    db: Session,
    *,
    delivery_id: int,
    buyer_phone: str | None = None,
    send_to_buyer: bool = False,
) -> dict:
    """Genera un PIN de respaldo de 6 dígitos de un solo uso cuando el cliente no tiene el QR."""
    delivery = db.get(Delivery, delivery_id)
    if delivery is None:
        return {"ok": False, "error": "No encontré ese pedido de entrega."}
    if delivery.status in ("entregado", "cancelado"):
        return {"ok": False, "error": "Ese pedido ya está cerrado."}
    req = db.get(DeliveryRequest, delivery.request_id)
    if req is None:
        return {"ok": False, "error": "Solicitud de entrega no encontrada."}
    if buyer_phone:
        try:
            norm = normalize_phone(buyer_phone)
        except ValueError:
            return {"ok": False, "error": "Teléfono inválido."}
        if req.buyer_phone != norm:
            return {"ok": False, "error": "Ese pedido no corresponde a tu número."}

    now = utcnow()
    # Revoca PINs anteriores sin usar para esta entrega
    db.execute(
        update(PinToken)
        .where(PinToken.delivery_id == delivery.id, PinToken.used_at.is_(None), PinToken.expires_at > now)
        .values(expires_at=now)
    )
    pin = f"{secrets.randbelow(1_000_000):06d}"
    expires = now + timedelta(minutes=PIN_TTL_MINUTES)
    db.add(
        PinToken(
            delivery_id=delivery.id,
            package_id=delivery.package_id,
            pin_hash=_pin_hash(delivery.id, pin),
            expires_at=expires,
        )
    )
    db.commit()
    if send_to_buyer:
        whatsapp.send_text(
            req.buyer_phone,
            f"Tu PIN de respaldo para la entrega {req.code} es {pin}. Díctaselo al repartidor SOLO cuando tengas "
            "el paquete en tus manos. Sirve una sola vez.",
        )
    return {
        "ok": True,
        "delivery_id": delivery.id,
        "codigo": req.code,
        "pin": pin,
        "vence": to_local(expires).strftime("%d/%m/%Y %H:%M"),
        "nota": "Dicta este PIN de 6 dígitos al repartidor al recibir tu paquete; sirve una sola vez.",
    }


def validate_pin_for_delivery(
    db: Session,
    *,
    delivery_id: int,
    courier_phone: str,
    pin: str,
) -> dict:
    """Valida el PIN de respaldo de 6 dígitos dictado por el cliente al repartidor."""
    delivery, req, courier, err = _resolve_assigned_delivery(db, delivery_id, courier_phone)
    if err is not None:
        if delivery is not None:
            _log_incident(
                db,
                tenant_id=req.tenant_id if req else None,
                delivery_id=delivery.id,
                courier_id=courier.id if courier else None,
                incident_type="pin_invalido",
                detail=err,
                reported_by_phone=courier.phone if courier else courier_phone,
            )
        return {"ok": False, "error": err}

    assert delivery is not None and req is not None and courier is not None
    clean_pin = "".join(c for c in (pin or "") if c.isdigit())
    if len(clean_pin) != 6:
        return {"ok": False, "error": "El PIN de respaldo debe tener exactamente 6 dígitos."}

    now = utcnow()
    p_hash = _pin_hash(delivery.id, clean_pin)
    pin_row = db.scalar(
        select(PinToken).where(PinToken.delivery_id == delivery.id, PinToken.pin_hash == p_hash)
    )
    reason: str | None = None
    if pin_row is None:
        reason = "PIN incorrecto para este pedido."
    elif pin_row.used_at is not None:
        reason = "Este PIN ya fue utilizado."
    elif pin_row.expires_at <= now:
        reason = "Este PIN de respaldo expiró."

    locked = False
    if pin_row is None:
        # Antifraude: cuenta los intentos fallidos sobre el PIN vigente; al 5º se anula y hay que pedir otro
        active = db.scalars(
            select(PinToken).where(
                PinToken.delivery_id == delivery.id, PinToken.used_at.is_(None), PinToken.expires_at > now
            )
        ).all()
        for row in active:
            row.failed_attempts = int(row.failed_attempts or 0) + 1
            if row.failed_attempts >= MAX_PIN_ATTEMPTS:
                row.expires_at = now
                locked = True
        if locked:
            reason = "Demasiados intentos con PIN incorrecto: el PIN se anuló. El cliente debe pedir uno nuevo."

    if reason is not None:
        intake_qr.log_qr_event(
            db,
            order_kind="delivery",
            order_id=delivery.id,
            package_id=delivery.package_id,
            qr_type="pin_respaldo",
            scanned_by_role="repartidor",
            scanned_by_id=courier.id,
            scanned_by_phone=courier.phone,
            result="invalido",
            reason=reason,
        )
        _log_incident(
            db,
            tenant_id=req.tenant_id,
            delivery_id=delivery.id,
            courier_id=courier.id,
            incident_type="pin_invalido",
            detail=reason,
            reported_by_phone=courier.phone,
        )
        return {"ok": False, "error": f"{reason} Entrega rechazada."}

    assert pin_row is not None
    claimed = db.execute(
        update(PinToken)
        .where(PinToken.id == pin_row.id, PinToken.used_at.is_(None), PinToken.expires_at > now)
        .values(used_at=now, used_by_phone=courier.phone)
        .returning(PinToken.id)
    ).first()
    if claimed is None:
        db.rollback()
        return {"ok": False, "error": "Este PIN ya fue utilizado. Entrega rechazada."}

    # Invalida también cualquier QR pendiente de ese paquete
    if delivery.package_id is not None:
        db.execute(
            update(QRToken)
            .where(QRToken.package_id == delivery.package_id, QRToken.used_at.is_(None))
            .values(used_at=now)
        )
        pkg = db.get(Package, delivery.package_id)
        if pkg is not None and pkg.state in pkgs.OPEN_STATES:
            pkg.state = "ENTREGADO"
            pkg.delivered_at = now
            pkgs.add_event(
                db,
                pkg.id,
                "ENTREGA_DOMICILIO",
                f"Entrega a domicilio validada con PIN de respaldo por repartidor {courier.name} ({courier.phone}).",
                None,
            )

    delivery.status = "entregado"
    delivery.delivered_at = now
    delivery.qr_validated_at = now
    delivery.qr_validated_by_phone = courier.phone
    delivery.validation_method = "pin"
    if delivery.package_id is not None:
        linked_pickup = db.scalar(select(Pickup).where(Pickup.package_id == delivery.package_id))
        if linked_pickup is not None:
            linked_pickup.status = "entregado_al_comprador"
    intake_qr.log_qr_event(
        db,
        order_kind="delivery",
        order_id=delivery.id,
        package_id=delivery.package_id,
        qr_type="pin_respaldo",
        scanned_by_role="repartidor",
        scanned_by_id=courier.id,
        scanned_by_phone=courier.phone,
        result="valido",
        reason=f"Entrega a domicilio {req.code} validada con PIN de respaldo",
    )
    comm = _record_delivery_commission(db, delivery, req)
    db.commit()

    when_bo = to_local(now).strftime("%d/%m/%Y %H:%M")
    whatsapp.send_text(
        req.buyer_phone,
        f"¡Listo! Confirmamos la entrega a domicilio de tu pedido {req.code} con PIN de respaldo ({when_bo}). "
        "El PIN quedó invalidado. ¿Cómo calificarías al repartidor del 1 al 5?",
    )
    return {
        "ok": True,
        "mensaje": "Entrega registrada con PIN de respaldo; PIN invalidado.",
        "delivery_id": delivery.id,
        "codigo": req.code,
        "estado": delivery.status,
        "metodo_validacion": "pin",
        "validado_en": when_bo,
        "repartidor_telefono": courier.phone,
        "comision_plataforma_bs": float(comm.commission_bs if comm else Decimal("3.00")),
    }
