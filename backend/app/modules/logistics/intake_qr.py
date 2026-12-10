"""QR de ingreso a paquetería (tipo 1) y bitácora auditable qr_events para los 3 tipos de QR.

Al escanear el QR de ingreso en paquetería:
1. Valida e invalida atómicamente el token de ingreso.
2. Muestra en pantalla comprador, teléfono, contenido declarado, peso y vendedor (sin captura manual).
3. Crea un Package estándar en la tabla existente `packages` y llama al flujo existente `send_arrival`
   para notificar automáticamente al comprador por WhatsApp sin modificar el flujo actual.
4. Registra el evento en `qr_events` y la comisión de Bs 3 del recojo (visible solo al Super Usuario).
"""
import re
import secrets
import unicodedata
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.timeutil import to_local, utcnow
from app.models import Package, Tenant, User
from app.modules.logistics import pricing
from app.modules.logistics.models import Pickup, PickupRequest, PlatformCommission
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


def _norm_name(value: str) -> str:
    raw = unicodedata.normalize("NFD", (value or "").lower())
    clean = "".join(ch for ch in raw if unicodedata.category(ch) != "Mn")
    clean = re.sub(r"\b(paqueteria|paqueterias|courier|envios|encomiendas|la|el|de)\b", " ", clean)
    return " ".join(re.findall(r"[a-z0-9]+", clean))


def resolve_destination_tenant(db: Session, name: str) -> Tenant | None:
    """Busca la paquetería registrada cuyo nombre coincide con el destino que indicó el vendedor."""
    target = _norm_name(name)
    if len(target) < 3:
        return None
    tenants = db.scalars(select(Tenant).where(Tenant.status == "active")).all()
    exact = [t for t in tenants if _norm_name(t.name) == target]
    if len(exact) == 1:
        return exact[0]
    partial = [t for t in tenants if target in _norm_name(t.name) or (_norm_name(t.name) and _norm_name(t.name) in target)]
    return partial[0] if len(partial) == 1 else None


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

    # Solo la paquetería de destino puede recibir el paquete (si el destino es una paquetería registrada)
    pending_pickup = db.scalar(
        select(Pickup).options(selectinload(Pickup.request)).where(Pickup.id == row.pickup_id)
    )
    if pending_pickup is not None and pending_pickup.request is not None:
        expected = resolve_destination_tenant(db, pending_pickup.request.destination_center_name)
        if expected is not None and expected.id != tenant.id:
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
                reason=f"Paquetería equivocada: el destino es {expected.name}",
                commit=True,
            )
            raise HTTPException(
                403, f"Este paquete va a {expected.name}. El QR solo puede escanearlo la paquetería de destino."
            )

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
        .options(selectinload(Pickup.request).selectinload(PickupRequest.items), selectinload(Pickup.courier))
        .where(Pickup.id == row.pickup_id)
    )
    if pickup is None:
        db.rollback()
        raise HTTPException(404, "Recojo asociado no encontrado")
    req = pickup.request

    # Crear 1 Package por cada destinatario registrado en el recojo (soporta lotes multi-comprador)
    raw_items = list(req.items)
    entries = (
        [
            {
                "item_obj": it,
                "buyer_name": it.buyer_name or "Comprador",
                "buyer_phone": it.buyer_phone or req.seller_phone,
                "buyer_zone": it.buyer_zone or "",
                "content": it.declared_content or req.declared_content or req.package_description or "Paquete",
                "weight_kg": it.weight_kg,
                "cod_on_delivery": it.cod_on_delivery,
                "cod_amount_bs": it.cod_amount_bs,
            }
            for it in raw_items
        ]
        if raw_items
        else [
            {
                "item_obj": None,
                "buyer_name": req.buyer_name or "Comprador",
                "buyer_phone": req.buyer_phone or req.seller_phone,
                "buyer_zone": req.buyer_zone or "",
                "content": req.declared_content or req.package_description or "Paquete ingresado por recojo",
                "weight_kg": req.weight_kg,
                "cod_on_delivery": req.cod_on_delivery,
                "cod_amount_bs": req.cod_amount_bs,
            }
        ]
    )

    created_pairs: list[tuple[Package, dict]] = []
    for entry in entries:
        desc = entry["content"]
        if entry["buyer_zone"]:
            desc = f"{desc} · Zona {entry['buyer_zone']}"
        if entry["cod_on_delivery"] and entry["cod_amount_bs"] > 0:
            desc = f"{desc} [Cobro en destino: Bs {entry['cod_amount_bs']:.2f}]"
        pkg = Package(
            tenant_id=tenant.id,
            code=pkgs.generate_code(db),
            buyer_phone=entry["buyer_phone"],
            buyer_name=entry["buyer_name"],
            sender=req.seller_name or "Vendedor",
            description=desc[:240],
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
        if entry["item_obj"] is not None:
            entry["item_obj"].package_id = pkg.id
        created_pairs.append((pkg, entry))

    first_pkg, first_entry = created_pairs[0]
    pickup.package_id = first_pkg.id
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
                package_id=first_pkg.id,
                order_code=req.code,
                commission_bs=req.platform_commission_bs or pricing.commission_pickup_bs(),
                courier_fee_bs=req.courier_fee_bs,
                center_fee_bs=req.center_fee_bs,
            )
        )

    log_qr_event(
        db,
        order_kind="pickup",
        order_id=pickup.id,
        package_id=first_pkg.id,
        qr_type="ingreso",
        scanned_by_role="paqueteria",
        scanned_by_id=user.id,
        scanned_by_phone=user.phone or "",
        result="valido",
        reason=f"Ingreso confirmado en {tenant.name}; {len(created_pairs)} paquete(s) creado(s)",
    )
    db.commit()

    # Dispara el flujo EXISTENTE de notificación automática a CADA comprador registrado
    created_summary = []
    any_notified = False
    for pkg, entry in created_pairs:
        notif = notif_service.send_arrival(db, pkg, tenant, user.id)
        if notif.status in ("sent", "simulated"):
            any_notified = True
        created_summary.append(
            {
                "package_id": pkg.id,
                "package_code": pkg.code,
                "comprador_nombre": entry["buyer_name"],
                "comprador_telefono": entry["buyer_phone"],
                "comprador_zona": entry["buyer_zone"],
                "contenido_declarado": entry["content"],
                "peso_kg": entry["weight_kg"],
                "cobro_destino": entry["cod_on_delivery"],
                "monto_cobro_destino_bs": float(entry["cod_amount_bs"]),
                "notificacion_estado": notif.status,
            }
        )
    if any_notified:
        pickup.status = "notificado_al_comprador"
        db.commit()

    codes_txt = ", ".join(f"{p['package_code']} ({p['comprador_nombre']})" for p in created_summary)
    whatsapp.send_text(
        req.seller_phone,
        f"¡Confirmado! Ingresaron {len(created_summary)} paquete(s) de tu recojo {req.code} en {tenant.name}: "
        f"{codes_txt}. Ya avisamos automáticamente a cada comprador.",
    )

    first_notif_status = created_summary[0]["notificacion_estado"]
    return {
        "ok": True,
        "mensaje": (
            f"Ingreso confirmado. Se crearon {len(created_summary)} paquete(s) y se notificó a cada comprador."
            if len(created_summary) > 1
            else f"Ingreso confirmado. Paquete {first_pkg.code} creado y comprador notificado."
        ),
        "pickup_id": pickup.id,
        "pickup_code": req.code,
        "pickup_status": pickup.status,
        "package_id": first_pkg.id,
        "package_code": first_pkg.code,
        "notificacion_estado": first_notif_status,
        "ingresado_en": to_local(now).strftime("%d/%m/%Y %H:%M"),
        "paquetes_creados": created_summary,
        "datos_paquete": {
            "comprador_nombre": first_entry["buyer_name"],
            "comprador_telefono": first_entry["buyer_phone"],
            "comprador_zona": first_entry["buyer_zone"],
            "contenido_declarado": first_entry["content"],
            "peso_kg": req.weight_kg,
            "cantidad_articulos": len(created_summary),
            "vendedor_nombre": req.seller_name,
            "cobro_destino": first_entry["cod_on_delivery"],
            "monto_cobro_destino_bs": float(first_entry["cod_amount_bs"]),
        },
    }
