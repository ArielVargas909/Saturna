"""QR de ingreso a paquetería (tipo 1) y bitácora auditable qr_events para los 3 tipos de QR.

Al escanear el QR de ingreso en paquetería:
1. Valida e invalida atómicamente el token de ingreso.
2. Muestra en pantalla comprador, teléfono, contenido declarado, peso y vendedor (sin captura manual).
3. Crea un Package estándar en la tabla existente `packages` y llama al flujo existente `send_arrival`
   para notificar automáticamente al comprador por WhatsApp sin modificar el flujo actual.
4. Registra el evento en `qr_events` y la comisión de Bs 3 del recojo (visible solo al Super Usuario).
"""
import secrets
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.timeutil import to_local, utcnow
from app.models import Package, Tenant, User
from app.modules.logistics import pricing
from app.modules.logistics.models import Pickup, PlatformCommission
from app.modules.logistics.rbac_models import IntakeQRToken, QREvent
from app.modules.notifications import service as notif_service
from app.modules.notifications import whatsapp
from app.modules.packages import service as pkgs
from app.modules.qr import service as qr_service

INTAKE_QR_TTL_HOURS = 72


def log_qr_event(
    db: Session,
    *,
    order_kind: str,
    order_id: int | None,
    package_id: int | None,
    qr_type: str,
    scanned_by_role: str,
    scanned_by_id: int | None = None,
    scanned_by_phone: str = "",
    result: str,
    reason: str = "",
    commit: bool = False,
) -> None:
    if not get_settings().feature_qr_events:
        return
    db.add(
        QREvent(
            order_kind=order_kind,
            order_id=order_id,
            package_id=package_id,
            qr_type=qr_type,
            scanned_by_role=scanned_by_role,
            scanned_by_id=scanned_by_id,
            scanned_by_phone=(scanned_by_phone or "")[:20],
            result=result,
            reason=(reason or "")[:500],
        )
    )
    if commit:
        db.commit()


def issue_intake_qr(db: Session, pickup_id: int, *, revoke_previous: bool = True) -> tuple[str, object]:
    """Emite un QR de ingreso de uso único al confirmar un recojo o al enviarlo al repartidor."""
    now = utcnow()
    if revoke_previous:
        db.execute(
            update(IntakeQRToken)
            .where(
                IntakeQRToken.pickup_id == pickup_id,
                IntakeQRToken.used_at.is_(None),
                IntakeQRToken.expires_at > now,
            )
            .values(expires_at=now)
        )
    token = "ING-" + secrets.token_urlsafe(24)
    expires = now + timedelta(hours=INTAKE_QR_TTL_HOURS)
    db.add(
        IntakeQRToken(
            pickup_id=pickup_id,
            token_hash=qr_service.hash_token(token),
            expires_at=expires,
        )
    )
    db.commit()
    return token, expires


def send_intake_qr_to_courier(db: Session, pickup: Pickup, courier) -> tuple[str, object, whatsapp.SendResult]:
    """Emite y envía la imagen PNG (RGB 8-bit) del QR de ingreso directo al WhatsApp del repartidor."""
    s = get_settings()
    token, expires = issue_intake_qr(db, pickup.id, revoke_previous=False)
    req = pickup.request
    caption = (
        f"QR de ingreso a paquetería para {req.code} → {req.destination_center_name}. "
        f"Muéstralo al encargado al dejar el paquete (uso único). Código: {token}"
    )
    img_url = f"{s.public_base_url.rstrip('/')}/logistics/intake-qr/image/{token}.png"
    res = None
    if not whatsapp.is_mock():
        png = qr_service.qr_png_bytes(token)
        media = whatsapp.upload_media(png)
        if media.ok:
            res = whatsapp.send_image_media(courier.phone, media.message_id, caption)
    if res is None:
        res = whatsapp.send_image(courier.phone, img_url, caption)
    return token, expires, res


def scan_intake_qr(db: Session, tenant: Tenant, user: User, raw_token: str) -> dict:
    """Escaneado por el encargado de la paquetería al recibir el paquete del repartidor."""
    if not get_settings().feature_intake_qr:
        raise HTTPException(404, "QR de ingreso desactivado por configuración")
    token = (raw_token or "").strip()
    if not token:
        raise HTTPException(422, "Envía el código QR de ingreso")

    now = utcnow()
    row = db.scalar(select(IntakeQRToken).where(IntakeQRToken.token_hash == qr_service.hash_token(token)))
    if row is None:
        log_qr_event(
            db,
            order_kind="pickup",
            order_id=None,
            package_id=None,
            qr_type="ingreso",
            scanned_by_role="paqueteria",
            scanned_by_id=user.id,
            scanned_by_phone=user.phone or "",
            result="invalido",
            reason="QR de ingreso inexistente o no reconocido",
            commit=True,
        )
        raise HTTPException(404, "QR de ingreso no válido")

    if row.used_at is not None:
        log_qr_event(
            db,
            order_kind="pickup",
            order_id=row.pickup_id,
            package_id=None,
            qr_type="ingreso",
            scanned_by_role="paqueteria",
            scanned_by_id=user.id,
            scanned_by_phone=user.phone or "",
            result="invalido",
            reason="Este QR de ingreso ya fue utilizado",
            commit=True,
        )
        raise HTTPException(409, "Este QR de ingreso ya fue escaneado")

    if row.expires_at <= now:
        log_qr_event(
            db,
            order_kind="pickup",
            order_id=row.pickup_id,
            package_id=None,
            qr_type="ingreso",
            scanned_by_role="paqueteria",
            scanned_by_id=user.id,
            scanned_by_phone=user.phone or "",
            result="invalido",
            reason="QR de ingreso expirado",
            commit=True,
        )
        raise HTTPException(410, "Este QR de ingreso expiró")

    # Invalidación atómica para impedir doble ingreso (y revoca otros tokens del mismo recojo)
    claimed = db.execute(
        update(IntakeQRToken)
        .where(IntakeQRToken.id == row.id, IntakeQRToken.used_at.is_(None), IntakeQRToken.expires_at > now)
        .values(used_at=now, used_by_user_id=user.id)
        .returning(IntakeQRToken.id)
    ).first()
    if claimed is None:
        db.rollback()
        raise HTTPException(409, "Este QR de ingreso ya fue escaneado")
    db.execute(
        update(IntakeQRToken)
        .where(
            IntakeQRToken.pickup_id == row.pickup_id,
            IntakeQRToken.id != row.id,
            IntakeQRToken.used_at.is_(None),
        )
        .values(used_at=now, used_by_user_id=user.id)
    )

    pickup = db.scalar(
        select(Pickup)
        .options(selectinload(Pickup.request), selectinload(Pickup.courier))
        .where(Pickup.id == row.pickup_id)
    )
    if pickup is None:
        db.rollback()
        raise HTTPException(404, "Recojo asociado no encontrado")
    req = pickup.request

    # Crear paquete estándar en la tabla existente `packages` (cero captura manual en paquetería)
    buyer_phone = req.buyer_phone or req.seller_phone
    buyer_name = req.buyer_name or "Comprador"
    description = req.declared_content or req.package_description or "Paquete ingresado por recojo"
    if req.cod_on_delivery and req.cod_amount_bs > 0:
        description = f"{description} [Cobro en destino: Bs {req.cod_amount_bs:.2f}]"[:240]

    pkg = Package(
        tenant_id=tenant.id,
        code=pkgs.generate_code(db),
        buyer_phone=buyer_phone,
        buyer_name=buyer_name,
        sender=req.seller_name or "Vendedor",
        description=description[:240],
        state="REGISTRADO",
        custody_deadline=now + timedelta(days=tenant.custody_days),
    )
    db.add(pkg)
    db.flush()
    pkgs.add_event(
        db,
        pkg.id,
        "INGRESO_QR",
        f"Ingresado vía QR de ingreso ({req.code}) desde vendedor {req.seller_name}.",
        user.id,
    )

    pickup.package_id = pkg.id
    pickup.status = "entregado_en_paqueteria"
    pickup.delivered_to_center_at = now
    pickup.intake_qr_validated_at = now
    pickup.intake_qr_scanned_by_user_id = user.id
    req.tenant_id = tenant.id

    # Registra comisión de plataforma Bs 3 por recojo (solo visible al Super Usuario)
    existing_comm = db.scalar(
        select(PlatformCommission).where(
            PlatformCommission.order_kind == "recojo",
            PlatformCommission.order_id == pickup.id,
        )
    )
    if existing_comm is None:
        db.add(
            PlatformCommission(
                tenant_id=tenant.id,
                order_kind="recojo",
                order_id=pickup.id,
                package_id=pkg.id,
                order_code=req.code,
                commission_bs=pricing.COMMISSION_PICKUP_BS,
                courier_fee_bs=req.courier_fee_bs,
                center_fee_bs=req.center_fee_bs,
            )
        )

    log_qr_event(
        db,
        order_kind="pickup",
        order_id=pickup.id,
        package_id=pkg.id,
        qr_type="ingreso",
        scanned_by_role="paqueteria",
        scanned_by_id=user.id,
        scanned_by_phone=user.phone or "",
        result="valido",
        reason=f"Ingreso confirmado en {tenant.name}; paquete {pkg.code} creado",
    )
    db.commit()

    # Dispara el flujo EXISTENTE de notificación automática al comprador sin modificarlo
    notif = notif_service.send_arrival(db, pkg, tenant, user.id)
    if notif.status in ("sent", "simulated"):
        pickup.status = "notificado_al_comprador"
        db.commit()

    whatsapp.send_text(
        req.seller_phone,
        f"¡Confirmado! Tu envío {req.code} ya ingresó en {tenant.name} (código {pkg.code}) "
        f"y avisamos automáticamente a {buyer_name}.",
    )

    # Respuesta operativa para pantalla de la paquetería (SIN comisiones ni desglose de precios)
    return {
        "ok": True,
        "mensaje": f"Ingreso confirmado. Paquete {pkg.code} creado y comprador notificado.",
        "pickup_id": pickup.id,
        "pickup_code": req.code,
        "pickup_status": pickup.status,
        "package_id": pkg.id,
        "package_code": pkg.code,
        "notificacion_estado": notif.status,
        "ingresado_en": to_local(now).strftime("%d/%m/%Y %H:%M"),
        "datos_paquete": {
            "comprador_nombre": buyer_name,
            "comprador_telefono": buyer_phone,
            "comprador_zona": req.buyer_zone,
            "contenido_declarado": req.declared_content or req.package_description,
            "peso_kg": req.weight_kg,
            "cantidad_articulos": req.num_items,
            "vendedor_nombre": req.seller_name,
            "cobro_destino": req.cod_on_delivery,
            "monto_cobro_destino_bs": float(req.cod_amount_bs),
        },
    }
