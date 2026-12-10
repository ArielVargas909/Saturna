"""QR de entrega en mano (siempre los escanea el repartidor) y bitácora auditable qr_events.

Flujo (sin ubicación en tiempo real, cada traspaso queda certificado con un QR de uso único):
- Vendedor → repartidor: el vendedor recibe un QR por WhatsApp al asignarse el repartidor y se lo muestra.
- Repartidor → paquetería: el encargado GENERA el QR en su panel cuando llega el repartidor.
- Repartidor → cliente (envío inmediato): el cliente recibe un QR por WhatsApp y se lo muestra al recibir.

Al escanear el QR de ingreso a paquetería:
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
CENTER_QR_TTL_MINUTES = 15
PURPOSES = ("ingreso", "recojo", "entrega")
ACTIVE_FOR_INTAKE = ("repartidor_asignado", "recogido", "en_transito_a_paqueteria")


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


def issue_intake_qr(
    db: Session,
    pickup_id: int | None,
    *,
    revoke_previous: bool = True,
    purpose: str = "ingreso",
    ttl: timedelta | None = None,
    tenant_id: int | None = None,
    user_id: int | None = None,
) -> tuple[str, object]:
    """Emite un QR de uso único (ingreso, recojo o entrega) que escaneará el repartidor."""
    now = utcnow()
    if revoke_previous and pickup_id is not None:
        db.execute(
            update(IntakeQRToken)
            .where(
                IntakeQRToken.pickup_id == pickup_id,
                IntakeQRToken.purpose == purpose,
                IntakeQRToken.used_at.is_(None),
                IntakeQRToken.expires_at > now,
            )
            .values(expires_at=now)
        )
    prefix = {"ingreso": "ING-", "recojo": "RQR-", "entrega": "EQR-"}.get(purpose, "ING-")
    token = prefix + secrets.token_urlsafe(24)
    expires = now + (ttl or timedelta(hours=INTAKE_QR_TTL_HOURS))
    db.add(
        IntakeQRToken(
            pickup_id=pickup_id,
            purpose=purpose,
            issued_by_tenant_id=tenant_id,
            issued_by_user_id=user_id,
            token_hash=qr_service.hash_token(token),
            expires_at=expires,
        )
    )
    db.commit()
    return token, expires


def send_handover_qr(db: Session, pickup: Pickup, *, purpose: str, phone: str, caption: str) -> str:
    """Envía por WhatsApp (imagen PNG) el QR que el vendedor o el cliente mostrará al repartidor."""
    s = get_settings()
    token, _ = issue_intake_qr(db, pickup.id, purpose=purpose)
    full_caption = f"{caption} Código: {token}"
    sent = None
    if not whatsapp.is_mock():
        media = whatsapp.upload_media(qr_service.qr_png_bytes(token))
        if media.ok:
            sent = whatsapp.send_image_media(phone, media.message_id, full_caption)
    if sent is None:
        img_url = f"{s.public_base_url.rstrip('/')}/logistics/intake-qr/image/{token}.png"
        whatsapp.send_image(phone, img_url, full_caption)
    return token


def issue_center_qr(db: Session, tenant: Tenant, user: User, pickup_id: int | None = None) -> dict:
    """La paquetería genera el QR de ingreso cuando el repartidor llega con el paquete (válido 15 min)."""
    if not get_settings().feature_intake_qr:
        raise HTTPException(404, "QR de ingreso desactivado por configuración")
    code = ""
    if pickup_id is not None:
        pickup = db.scalar(select(Pickup).options(selectinload(Pickup.request)).where(Pickup.id == pickup_id))
        if pickup is None:
            raise HTTPException(404, "Recojo no encontrado")
        expected = resolve_destination_tenant(db, pickup.request.destination_center_name)
        if expected is not None and expected.id != tenant.id:
            raise HTTPException(403, f"Este recojo va a {expected.name}, no a tu paquetería.")
        if pickup.intake_qr_validated_at is not None:
            raise HTTPException(409, "Este recojo ya fue ingresado")
        code = pickup.request.code
    token, expires = issue_intake_qr(
        db,
        pickup_id,
        revoke_previous=pickup_id is not None,
        purpose="ingreso",
        ttl=timedelta(minutes=CENTER_QR_TTL_MINUTES),
        tenant_id=tenant.id,
        user_id=user.id,
    )
    return {
        "ok": True,
        "token": token,
        "qr_data_uri": qr_service.qr_data_uri(token),
        "pickup_id": pickup_id,
        "codigo": code,
        "paqueteria": tenant.name,
        "vence": to_local(expires).strftime("%H:%M"),
        "vence_minutos": CENTER_QR_TTL_MINUTES,
        "mensaje": "Pide al repartidor que escanee este QR desde su portal para registrar el ingreso.",
    }


def scan_intake_qr(db: Session, tenant: Tenant, user: User, raw_token: str) -> dict:
    """La paquetería ya no escanea: el QR lo genera ella y lo escanea el repartidor."""
    raise HTTPException(
        409,
        "Ahora el QR de ingreso lo genera la paquetería y lo escanea el repartidor desde su portal. "
        "Usa el botón 'Generar QR de ingreso' en tu panel.",
    )


def _reject(db: Session, row, pickup_id, actor_phone: str, qr_type: str, reason: str, status: int, msg: str):
    log_qr_event(
        db,
        order_kind="pickup",
        order_id=pickup_id,
        package_id=None,
        qr_type=qr_type,
        scanned_by_role="repartidor",
        scanned_by_phone=actor_phone,
        result="invalido",
        reason=reason,
        commit=True,
    )
    raise HTTPException(status, msg)


def _gps_check(
    db: Session,
    pickup: Pickup,
    courier,
    lat: float | None,
    lng: float | None,
    exp_lat: float | None,
    exp_lng: float | None,
    label: str,
) -> str | None:
    """Antifraude: si el repartidor escanea lejos del punto esperado se registra un incidente (no bloquea,
    porque el GPS del celular puede fallar; la central lo revisa)."""
    from app.core.config import get_settings
    from app.modules.logistics.models import LogisticsIncident
    from app.modules.logistics.pricing import haversine_km

    if None in (lat, lng, exp_lat, exp_lng):
        return None
    dist = haversine_km(lat, lng, exp_lat, exp_lng)
    tol = float(get_settings().scan_gps_tolerance_km or 0)
    if tol <= 0 or dist <= tol:
        return None
    db.add(
        LogisticsIncident(
            tenant_id=pickup.request.tenant_id,
            order_kind="pickup",
            order_id=pickup.id,
            courier_id=courier.id,
            incident_type="ubicacion_sospechosa",
            detail=f"QR de {label} escaneado a {dist:.1f} km del punto esperado (tolerancia {tol:.1f} km).",
            reported_by_phone=courier.phone,
        )
    )
    db.commit()
    return f"Ojo: escaneaste a {dist:.1f} km del punto de {label}. Quedó registrado para revisión."


def courier_scan(
    db: Session,
    courier,
    raw_token: str,
    payment_method: str = "",
    *,
    lat: float | None = None,
    lng: float | None = None,
) -> dict:
    """El repartidor escanea el QR del vendedor (recojo), de la paquetería (ingreso) o del cliente (entrega)."""
    from app.modules.logistics import service as log_svc

    token = (raw_token or "").strip()
    if not token:
        raise HTTPException(422, "Escanea o escribe el código QR")
    now = utcnow()
    row = db.scalar(select(IntakeQRToken).where(IntakeQRToken.token_hash == qr_service.hash_token(token)))
    if row is None:
        _reject(db, None, None, courier.phone, "desconocido", "QR inexistente", 404, "Este QR no es de Saturna o no es válido.")
    qr_type = row.purpose or "ingreso"
    if row.used_at is not None:
        _reject(db, row, row.pickup_id, courier.phone, qr_type, "QR ya usado", 409, "Este QR ya fue usado.")
    if row.expires_at <= now:
        msg = "Este QR expiró. Pide que generen uno nuevo." if qr_type == "ingreso" else "Este QR expiró."
        _reject(db, row, row.pickup_id, courier.phone, qr_type, "QR expirado", 410, msg)

    if qr_type == "ingreso":
        tenant = db.get(Tenant, row.issued_by_tenant_id) if row.issued_by_tenant_id else None
        if tenant is None:
            _reject(db, row, row.pickup_id, courier.phone, qr_type, "QR sin paquetería emisora", 409,
                    "Este QR de ingreso no fue generado por una paquetería. Pide al encargado que genere uno.")
        candidates = db.scalars(
            select(Pickup)
            .options(selectinload(Pickup.request))
            .where(
                Pickup.courier_id == courier.id,
                Pickup.status.in_(ACTIVE_FOR_INTAKE),
                Pickup.intake_qr_validated_at.is_(None),
            )
            .order_by(Pickup.id)
        ).all()
        if row.pickup_id is not None:
            candidates = [p for p in candidates if p.id == row.pickup_id]
        candidates = [p for p in candidates if p.request.service_mode != "inmediato"]
        if not candidates:
            _reject(db, row, row.pickup_id, courier.phone, qr_type, "Sin recojo activo para esta paquetería", 404,
                    "No tienes un paquete pendiente de entregar en esta paquetería.")
        matching = []
        for p in candidates:
            expected = resolve_destination_tenant(db, p.request.destination_center_name)
            if expected is None or expected.id == tenant.id:
                matching.append(p)
        if not matching:
            dest = candidates[0].request.destination_center_name
            _reject(db, row, candidates[0].id, courier.phone, qr_type, f"Paquetería equivocada (destino {dest})", 403,
                    f"Este paquete va a {dest}, no a {tenant.name}.")
        pickup = matching[0]
        claimed = db.execute(
            update(IntakeQRToken)
            .where(IntakeQRToken.id == row.id, IntakeQRToken.used_at.is_(None))
            .values(used_at=now, used_by_user_id=row.issued_by_user_id, pickup_id=pickup.id)
            .returning(IntakeQRToken.id)
        ).first()
        if claimed is None:
            db.rollback()
            raise HTTPException(409, "Este QR ya fue usado.")
        pickup = db.scalar(
            select(Pickup)
            .options(selectinload(Pickup.request).selectinload(PickupRequest.items), selectinload(Pickup.courier))
            .where(Pickup.id == pickup.id)
        )
        res = _complete_intake(db, pickup, tenant, row.issued_by_user_id, "repartidor", courier.phone)
        res["mensaje_repartidor"] = f"¡Listo! Ingreso registrado en {tenant.name}. Ya avisamos al vendedor y a cada comprador."
        if warn := _gps_check(db, pickup, courier, lat, lng, tenant.latitude, tenant.longitude, "la paquetería"):
            res["alerta_ubicacion"] = warn
        return res

    method = (payment_method or "").strip().lower()
    if method not in log_svc.PAYMENT_METHODS:
        raise HTTPException(422, "Indica cómo te pagaron: efectivo o QR.")
    pickup = db.scalar(select(Pickup).options(selectinload(Pickup.request)).where(Pickup.id == row.pickup_id))
    if pickup is None or pickup.courier_id != courier.id:
        _reject(db, row, row.pickup_id, courier.phone, qr_type, "Repartidor no asignado", 403,
                "Este QR es de un pedido que no está asignado a ti.")
    claimed = db.execute(
        update(IntakeQRToken)
        .where(IntakeQRToken.id == row.id, IntakeQRToken.used_at.is_(None))
        .values(used_at=now)
        .returning(IntakeQRToken.id)
    ).first()
    if claimed is None:
        db.rollback()
        raise HTTPException(409, "Este QR ya fue usado.")
    log_qr_event(
        db,
        order_kind="pickup",
        order_id=pickup.id,
        package_id=None,
        qr_type=qr_type,
        scanned_by_role="repartidor",
        scanned_by_phone=courier.phone,
        result="valido",
        reason="Paquete recibido del vendedor" if qr_type == "recojo" else "Paquete entregado al cliente",
    )
    db.commit()
    req = pickup.request
    if qr_type == "recojo":
        res = log_svc.mark_picked_up(db, pickup, courier, method)
        warn = _gps_check(db, pickup, courier, lat, lng, req.pickup_lat, req.pickup_lng, "recojo del vendedor")
    else:
        res = log_svc.mark_delivered_to_buyer(db, pickup, courier, method)
        warn = _gps_check(db, pickup, courier, lat, lng, req.dest_lat, req.dest_lng, "entrega al cliente")
    if warn:
        res["alerta_ubicacion"] = warn
    return res


def _complete_intake(db: Session, pickup: Pickup, tenant: Tenant, user_id: int | None, actor_role: str, actor_phone: str) -> dict:
    now = utcnow()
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
            user_id,
        )
        if entry["item_obj"] is not None:
            entry["item_obj"].package_id = pkg.id
        created_pairs.append((pkg, entry))

    first_pkg, first_entry = created_pairs[0]
    pickup.package_id = first_pkg.id
    pickup.status = "entregado_en_paqueteria"
    pickup.delivered_to_center_at = now
    pickup.intake_qr_validated_at = now
    pickup.intake_qr_scanned_by_user_id = user_id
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
        scanned_by_role=actor_role,
        scanned_by_id=user_id,
        scanned_by_phone=actor_phone,
        result="valido",
        reason=f"Ingreso confirmado en {tenant.name}; {len(created_pairs)} paquete(s) creado(s)",
    )
    db.commit()

    # Dispara el flujo EXISTENTE de notificación automática a CADA comprador registrado
    created_summary = []
    any_notified = False
    for pkg, entry in created_pairs:
        notif = notif_service.send_arrival(db, pkg, tenant, user_id)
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
