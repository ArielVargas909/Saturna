"""Lógica de negocio de primera milla (recojo), última milla (entrega), repartidores, evidencia y comisiones."""
import secrets
import string
from datetime import datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, object_session, selectinload

from app.core.config import get_settings
from app.core.phone import normalize_phone
from app.core.timeutil import to_local, utcnow
from app.models import Package, Tenant
from app.modules.logistics import credits, intake_qr, pricing, qr_delivery
from app.modules.logistics import partners as partners_svc
from app.modules.logistics.models import (
    Courier,
    CourierDocument,
    CourierRating,
    CourierSettlement,
    Delivery,
    DeliveryRequest,
    OrderPayment,
    PartnerPackageCenter,
    Pickup,
    PickupItem,
    PickupRequest,
    PlatformCommission,
    Seller,
    TransferEvidence,
)
from app.modules.logistics.rbac_models import Buyer
from app.modules.notifications import whatsapp
from app.modules.packages import service as pkgs
from app.modules.qr import service as qr_service

ALPHABET = string.ascii_uppercase + string.digits
ACTIVE_PICKUP_STATES = ("repartidor_asignado", "recogido", "en_transito_a_paqueteria")
ACTIVE_DELIVERY_STATES = ("asignado", "en_camino")
CLOSED_PICKUP_STATES = ("entregado_en_paqueteria", "notificado_al_comprador", "entregado_al_comprador", "cancelado")
SCHEDULE_MIN_LEAD = timedelta(minutes=15)
SCHEDULE_MAX_AHEAD = timedelta(days=14)
RATING_MIN_AVG = 4.0
RATING_BLOCK_DAYS = 7


def _gen_code(db: Session, model, prefix: str) -> str:
    for _ in range(15):
        code = f"{prefix}-" + "".join(secrets.choice(ALPHABET) for _ in range(6))
        if db.scalar(select(model.id).where(model.code == code)) is None:
            return code
    raise RuntimeError(f"No se pudo generar código único {prefix}")


def _clean_phone(raw: str) -> str:
    try:
        return normalize_phone(raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def app_root_url() -> str:
    """Raíz pública de la app web (frontend), deducida del formulario de repartidor."""
    return (get_settings().courier_form_url or "").split("#", 1)[0].rstrip("/")


def courier_form_short_link() -> str:
    """Enlace al formulario de repartidor SIN '#': algunos navegadores de WhatsApp pierden lo que va tras el '#'
    y abrían la portada (registro de paquetería). /r/repartidor/ es una página estática que redirige."""
    s = get_settings()
    root = app_root_url()
    if root.startswith("http") and "#" in (s.courier_form_url or ""):
        return f"{root}/r/repartidor/"
    return s.courier_form_url


def maps_link(lat: float | None, lng: float | None) -> str:
    if lat is None or lng is None:
        return ""
    return f"https://maps.google.com/?q={lat:.6f},{lng:.6f}"


def _destination_map(db: Session, req: PickupRequest) -> str:
    if req.service_mode == "inmediato":
        return maps_link(req.dest_lat, req.dest_lng)
    center = intake_qr.resolve_destination_tenant(db, req.destination_center_name)
    if center is None:
        return ""
    return maps_link(center.latitude, center.longitude) or (center.maps_url or "")


def courier_portal_link(courier_phone: str = "") -> str:
    """Enlace al portal del repartidor, con su teléfono ya escrito para que solo pida el código de acceso."""
    s = get_settings()
    base = (s.courier_portal_url or "").strip()
    if not base:
        root = app_root_url()
        base = f"{root}/r/portal/" if root.startswith("http") else "/#/courier"
    digits = "".join(ch for ch in (courier_phone or "") if ch.isdigit())
    local = digits[-8:] if len(digits) >= 8 else digits
    return f"{base}?tel={local}" if local else base


def is_courier_eligible(courier: Courier, now=None) -> tuple[bool, str]:
    now = now or utcnow()
    if courier.status != "activo":
        return False, f"El repartidor está en estado '{courier.status}' (requiere aprobación)."
    if not courier.accepted_liability:
        return False, "El repartidor aún no aceptó la regla de responsabilidad por pérdida en tránsito."
    if courier.blocked_until is not None and courier.blocked_until > now:
        until = to_local(courier.blocked_until).strftime("%d/%m/%Y %H:%M")
        return False, f"Repartidor bloqueado por calificación < 4.0 hasta {until}."
    db = object_session(courier)
    if db is not None:
        bal = courier_balance(db, courier.id)
        if bal["bloqueado_por_deuda"]:
            return False, (
                f"{courier.name} debe Bs {bal['deuda_bs']:.2f} de comisiones (límite Bs {bal['limite_bs']:.2f}). "
                "No recibe pedidos hasta pagar."
            )
    return True, ""


def courier_balance(db: Session, courier_id: int) -> dict:
    """Saldo del repartidor con Saturna.

    - Cobro en efectivo: el repartidor se queda con todo y le debe a Saturna la comisión.
    - Cobro con QR: la plata entra a Saturna y Saturna le debe al repartidor su parte (monto - comisión).
    - Liquidaciones: pagos registrados por el superadmin (positivo = el repartidor pagó).
    deuda_bs > 0 = el repartidor debe; < 0 = Saturna le debe.
    """
    pays = db.scalars(select(OrderPayment).where(OrderPayment.courier_id == courier_id)).all()
    settled = db.scalar(
        select(func.coalesce(func.sum(CourierSettlement.amount_bs), 0)).where(CourierSettlement.courier_id == courier_id)
    )
    debe_efectivo = sum(float(p.commission_bs) for p in pays if p.method == "efectivo")
    saturna_debe_qr = sum(float(p.amount_bs) - float(p.commission_bs) for p in pays if p.method == "qr")
    pagado = float(settled or 0)
    deuda = round(debe_efectivo - saturna_debe_qr - pagado, 2)
    limite = float(get_settings().courier_debt_limit_bs or 0)
    return {
        "comisiones_en_efectivo_bs": round(debe_efectivo, 2),
        "cobrado_por_qr_para_repartidor_bs": round(saturna_debe_qr, 2),
        "liquidado_bs": round(pagado, 2),
        "deuda_bs": deuda,
        "limite_bs": limite,
        "bloqueado_por_deuda": limite > 0 and deuda > limite,
    }


def register_settlement(db: Session, courier_id: int, amount_bs: Decimal, method: str = "qr", note: str = "") -> dict:
    courier = db.get(Courier, courier_id)
    if courier is None:
        raise HTTPException(404, "Repartidor no encontrado")
    if amount_bs == 0:
        raise HTTPException(422, "El monto no puede ser cero")
    db.add(CourierSettlement(courier_id=courier_id, amount_bs=amount_bs, method=method[:16], note=note[:200]))
    db.commit()
    bal = courier_balance(db, courier_id)
    if amount_bs > 0:
        whatsapp.send_text(
            courier.phone,
            f"Recibimos tu pago de Bs {amount_bs:.2f}. Tu saldo pendiente con Saturna es Bs {max(bal['deuda_bs'], 0):.2f}.",
        )
    return {"ok": True, "repartidor": courier.name, **bal}


def courier_balances(db: Session) -> list[dict]:
    couriers = db.scalars(select(Courier).order_by(Courier.name)).all()
    out = []
    for c in couriers:
        bal = courier_balance(db, c.id)
        if bal["comisiones_en_efectivo_bs"] or bal["cobrado_por_qr_para_repartidor_bs"] or bal["liquidado_bs"]:
            out.append({"courier_id": c.id, "nombre": c.name, "telefono": c.phone, **bal})
    return out


def register_seller(
    db: Session,
    *,
    phone: str,
    name: str,
    address: str = "",
    zone: str = "Centro",
    seller_type: str = "domicilio_particular",
    trusted_center_name: str = "",
    tenant_id: int | None = None,
) -> Seller:
    norm = _clean_phone(phone)
    stype = "local_comercial" if seller_type == "local_comercial" else "domicilio_particular"
    seller = db.scalar(select(Seller).where(Seller.phone == norm))
    if seller is None:
        seller = Seller(
            tenant_id=tenant_id,
            phone=norm,
            name=name.strip(),
            address=address.strip(),
            zone=zone.strip() or "Centro",
            seller_type=stype,
            trusted_center_name=trusted_center_name.strip(),
        )
        db.add(seller)
    else:
        seller.name = name.strip() or seller.name
        if address.strip():
            seller.address = address.strip()
        if zone.strip():
            seller.zone = zone.strip()
        seller.seller_type = stype
        if trusted_center_name.strip():
            seller.trusted_center_name = trusted_center_name.strip()
    db.commit()
    db.refresh(seller)
    return seller


def register_courier(
    db: Session,
    *,
    phone: str,
    name: str,
    ci_number: str = "",
    vehicle_type: str = "moto",
    zones: list[str] | None = None,
    accepted_liability: bool = False,
    ci_media_ref: str = "",
    ci_front_media_ref: str = "",
    ci_back_media_ref: str = "",
    rejap_media_ref: str = "",
    vehicle_media_ref: str = "",
) -> Courier:
    norm = _clean_phone(phone)
    raw_v = (vehicle_type or "").lower()
    vtype = "bici" if raw_v in ("bici", "bicicleta") else ("scooter" if raw_v == "scooter" else "moto")
    clean_zones = [z.strip() for z in (zones or ["Centro"]) if z and z.strip()] or ["Centro"]
    courier = db.scalar(select(Courier).where(Courier.phone == norm))
    if courier is None:
        note = f"CI: {ci_number.strip()}" if ci_number.strip() else ""
        courier = Courier(
            phone=norm,
            name=name.strip(),
            vehicle_type=vtype,
            zones=clean_zones,
            status="pendiente_verificacion",
            accepted_liability=bool(accepted_liability),
            notes=note,
        )
        db.add(courier)
        db.flush()
    else:
        courier.name = name.strip() or courier.name
        courier.vehicle_type = vtype
        courier.zones = clean_zones
        if accepted_liability:
            courier.accepted_liability = True
        if ci_number.strip() and f"CI: {ci_number.strip()}" not in courier.notes:
            courier.notes = (f"{courier.notes} | CI: {ci_number.strip()}".strip(" |"))[:300]

    for doc_type, ref in (
        ("ci", ci_media_ref),
        ("ci_anverso", ci_front_media_ref),
        ("ci_reverso", ci_back_media_ref),
        ("rejap", rejap_media_ref),
        ("vehiculo", vehicle_media_ref),
    ):
        if ref.strip():
            db.add(CourierDocument(courier_id=courier.id, doc_type=doc_type, media_ref=ref.strip()))

    db.commit()
    return db.scalar(
        select(Courier).options(selectinload(Courier.documents)).where(Courier.id == courier.id)
    )


def attach_courier_document(db: Session, courier_phone: str, doc_type: str, media_ref: str) -> CourierDocument:
    norm = _clean_phone(courier_phone)
    courier = db.scalar(select(Courier).where(Courier.phone == norm))
    if courier is None:
        raise HTTPException(404, "Repartidor no encontrado")
    if doc_type not in ("ci", "ci_anverso", "ci_reverso", "rejap", "vehiculo"):
        raise HTTPException(422, "Tipo de documento inválido (ci, ci_anverso, ci_reverso, rejap, vehiculo)")
    doc = CourierDocument(courier_id=courier.id, doc_type=doc_type, media_ref=media_ref.strip())
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def set_courier_status(
    db: Session,
    courier_id: int,
    *,
    status: str,
    admin_user_id: int | None = None,
    notes: str = "",
    unblock: bool = False,
) -> Courier:
    courier = db.scalar(
        select(Courier).options(selectinload(Courier.documents)).where(Courier.id == courier_id)
    )
    if courier is None:
        raise HTTPException(404, "Repartidor no encontrado")
    courier.status = status
    if notes.strip():
        courier.notes = notes.strip()
    if status == "activo":
        courier.approved_by = admin_user_id
        courier.approved_at = utcnow()
        for doc in courier.documents:
            doc.verified = True
    if unblock:
        courier.blocked_until = None
    db.commit()
    db.refresh(courier)
    if status == "activo":
        whatsapp.send_text(
            courier.phone,
            f"¡Felicidades {courier.name}! Tu cuenta de repartidor Saturna fue aprobada. "
            "Recibirás pedidos directamente por este chat de WhatsApp.",
        )
    elif status == "suspendido":
        whatsapp.send_text(
            courier.phone,
            f"Hola {courier.name}, tu cuenta de repartidor fue suspendida temporalmente. "
            "Contacta a soporte si necesitas revisión.",
        )
    return courier


CONTENT_KEY_HINTS = ("conten", "descrip", "product", "articul", "detalle", "item", "que_lleva", "objeto")


def _item_content(raw_it: dict) -> str:
    """Contenido del paquete aunque el modelo de IA use otra clave (contenido_paquete, descripcion, producto...)."""
    for key in ("declared_content", "contenido", "descripcion", "content", "description"):
        if str(raw_it.get(key) or "").strip():
            return str(raw_it[key]).strip()
    for key, val in raw_it.items():
        if any(h in str(key).lower() for h in CONTENT_KEY_HINTS) and str(val or "").strip():
            return str(val).strip()
    return ""


def create_pickup_order(
    db: Session,
    *,
    seller_phone: str,
    seller_name: str,
    seller_type: str,
    pickup_address: str,
    pickup_zone: str,
    extra_km: float = 0.0,
    weight_kg: float = 1.0,
    oversized: bool = False,
    num_items: int = 1,
    restricted_window: bool = False,
    time_window: str = "",
    partner_center_id: int | None = None,
    destination_center_name: str = "",
    package_description: str = "",
    buyer_name: str = "",
    buyer_phone: str = "",
    buyer_zone: str = "",
    buyer_address: str = "",
    declared_content: str = "",
    cod_on_delivery: bool = False,
    cod_amount_bs: Decimal = Decimal("0.00"),
    items: list[dict] | None = None,
    center_fee_bs: Decimal = Decimal("0.00"),
    optional_delivery_fee_bs: Decimal = Decimal("0.00"),
    tenant_id: int | None = None,
    service_mode: str = "paqueteria",
    pickup_lat: float | None = None,
    pickup_lng: float | None = None,
    dest_lat: float | None = None,
    dest_lng: float | None = None,
    scheduled_at: datetime | None = None,
) -> tuple[PickupRequest, Pickup, dict]:
    immediate = service_mode == "inmediato"
    validate_schedule(scheduled_at)
    norm = _clean_phone(seller_phone)
    seller = db.scalar(select(Seller).where(Seller.phone == norm))
    if seller is None:
        seller = register_seller(
            db,
            phone=norm,
            name=seller_name or "Vendedor",
            address=pickup_address,
            zone=pickup_zone,
            seller_type=seller_type,
            trusted_center_name=destination_center_name,
            tenant_id=tenant_id,
        )

    dest_name = destination_center_name.strip()
    effective_center_fee = Decimal(str(center_fee_bs or 0))
    if partner_center_id is not None:
        partner = db.scalar(
            select(PartnerPackageCenter)
            .options(selectinload(PartnerPackageCenter.prices))
            .where(PartnerPackageCenter.id == partner_center_id, PartnerPackageCenter.active.is_(True))
        )
        if partner is None:
            raise HTTPException(404, "Paquetería aliada no encontrada")
        dest_name = partner.name
        # La tarifa de la paquetería NO se suma al recojo: el vendedor paga lo mismo que se le cotizó
        # (la paquetería cobra su envío directamente en mostrador).
    elif dest_name:
        partner = partners_svc.find_partner_by_name(db, dest_name)
        if partner is not None:
            partner_center_id = partner.id
            dest_name = partner.name

    # Normaliza la lista de paquetes/destinatarios (soporta 1 o N compradores distintos en un mismo recojo)
    normalized_items: list[dict] = []
    for raw_it in items or []:
        if not isinstance(raw_it, dict):
            continue
        it_name = str(raw_it.get("buyer_name") or raw_it.get("comprador_nombre") or raw_it.get("nombre") or "").strip()
        it_phone_raw = str(
            raw_it.get("buyer_phone") or raw_it.get("comprador_telefono") or raw_it.get("telefono") or ""
        ).strip()
        it_zone = str(raw_it.get("buyer_zone") or raw_it.get("comprador_zona") or raw_it.get("zona") or "").strip()
        it_addr = str(
            raw_it.get("buyer_address") or raw_it.get("comprador_direccion") or raw_it.get("direccion") or ""
        ).strip()
        it_content = _item_content(raw_it)
        if not (it_name or it_phone_raw or it_content):
            continue
        it_phone = _clean_phone(it_phone_raw) if it_phone_raw else ""
        it_weight = float(raw_it.get("weight_kg") or raw_it.get("peso_kg") or max(0.5, weight_kg / max(1, len(items or [1]))))
        it_cod = bool(raw_it.get("cod_on_delivery") or raw_it.get("cobro_destino") or False)
        it_cod_amt = Decimal(str(raw_it.get("cod_amount_bs") or raw_it.get("monto_cobro_destino_bs") or 0))
        normalized_items.append(
            {
                "buyer_name": it_name or "Comprador",
                "buyer_phone": it_phone,
                "buyer_zone": it_zone,
                "buyer_address": it_addr,
                "declared_content": it_content or declared_content or package_description or "Paquete",
                "weight_kg": it_weight,
                "cod_on_delivery": it_cod,
                "cod_amount_bs": it_cod_amt,
            }
        )

    if not normalized_items and (buyer_name.strip() or buyer_phone.strip()):
        normalized_items.append(
            {
                "buyer_name": buyer_name.strip() or "Comprador",
                "buyer_phone": _clean_phone(buyer_phone) if buyer_phone.strip() else "",
                "buyer_zone": buyer_zone.strip(),
                "buyer_address": buyer_address.strip(),
                "declared_content": (declared_content or package_description or "Paquete").strip(),
                "weight_kg": float(weight_kg or 1.0),
                "cod_on_delivery": bool(cod_on_delivery),
                "cod_amount_bs": Decimal(str(cod_amount_bs or 0)),
            }
        )

    if immediate:
        if len(normalized_items) != 1 or not normalized_items[0]["buyer_phone"]:
            raise HTTPException(422, "El envío inmediato es para un solo cliente: necesito su nombre y teléfono.")
        if dest_lat is None or dest_lng is None:
            raise HTTPException(422, "Para el envío inmediato necesito la ubicación GPS del cliente.")
        dest_name = "Entrega directa al cliente"
    effective_num_items = max(int(num_items or 1), len(normalized_items) or 1)
    if limit_msg := pricing.check_pickup_limits(num_items=effective_num_items, extra_km=extra_km, weight_kg=weight_kg):
        raise HTTPException(422, limit_msg)

    # Paquetería de destino: si el nombre coincide con una paquetería registrada, el pedido queda a su nombre
    # (así solo ella puede escanear el QR de ingreso y lo ve en su panel operativo)
    dest_tenant = None if immediate else intake_qr.resolve_destination_tenant(db, dest_name)
    if dest_tenant is not None:
        tenant_id = dest_tenant.id
        dest_name = dest_tenant.name

    quote = pricing.quote_pickup(
        seller_type=seller_type,
        zone=pickup_zone,
        extra_km=extra_km,
        weight_kg=weight_kg,
        oversized=oversized,
        num_items=effective_num_items,
        restricted_window=restricted_window,
        center_fee_bs=effective_center_fee,
        optional_delivery_fee_bs=optional_delivery_fee_bs,
    )
    dec = quote["_decimals"]
    delivery_fee = Decimal("0.00")
    if immediate:
        dq = pricing.quote_immediate_delivery(pickup_lat, pickup_lng, dest_lat, dest_lng)
        delivery_fee = Decimal(str(dq["total_bs"]))
        quote["entrega_inmediata"] = dq

    check_new_seller_limit(db, seller)
    credits_need = credits.credits_needed(len(normalized_items) or effective_num_items, immediate)
    if credits.prepaid_mode():
        credits.ensure_welcome(db, seller)
        have = credits.balance(db, seller.id)
        if have < credits_need:
            db.commit()  # guarda el regalo de bienvenida aunque el pedido no alcance
            raise HTTPException(402, credits.insufficient_message(have, credits_need))
        quote["creditos_saturna"] = credits_need
        quote["tarifa_servicio_saturna_bs"] = round(credits_need * get_settings().credit_price_bs, 2)
        quote["nota_cobro"] = (
            "La tarifa de servicio de Saturna ya está pagada con tus créditos; al repartidor le pagas solo el total."
        )

    def _upsert_buyer(phone_val: str, name_val: str, zone_val: str, addr_val: str) -> int | None:
        if not phone_val:
            return None
        b = db.scalar(select(Buyer).where(Buyer.phone == phone_val))
        if b is None:
            b = Buyer(phone=phone_val, name=name_val or "Comprador", zone=zone_val, address=addr_val)
            db.add(b)
            db.flush()
        else:
            if name_val:
                b.name = name_val
            if zone_val:
                b.zone = zone_val
            if addr_val:
                b.address = addr_val
        return b.id

    first_item = normalized_items[0] if normalized_items else None
    buyer_id = (
        _upsert_buyer(
            first_item["buyer_phone"],
            first_item["buyer_name"],
            first_item["buyer_zone"],
            first_item["buyer_address"],
        )
        if first_item
        else None
    )
    summary_buyer_name = (
        ", ".join(it["buyer_name"] for it in normalized_items)[:120]
        if len(normalized_items) > 1
        else (first_item["buyer_name"] if first_item else buyer_name.strip())
    )
    summary_buyer_phone = first_item["buyer_phone"] if first_item else ""
    summary_content = (
        f"{len(normalized_items)} paquetes ({', '.join(it['buyer_name'] for it in normalized_items)})"[:300]
        if len(normalized_items) > 1
        else (first_item["declared_content"] if first_item else (declared_content or package_description).strip())
    )

    req = PickupRequest(
        code=_gen_code(db, PickupRequest, "REC"),
        tenant_id=tenant_id,
        seller_id=seller.id,
        seller_phone=norm,
        seller_name=(seller_name or seller.name).strip(),
        seller_type=quote["tipo_vendedor"],
        pickup_address=pickup_address.strip(),
        pickup_zone=pickup_zone.strip() or "Centro",
        extra_km=quote["km_adicionales"],
        weight_kg=quote["peso_kg"],
        oversized=quote["voluminoso"],
        num_items=quote["cantidad_articulos"],
        restricted_window=quote["ventana_horaria_restringida"],
        time_window=time_window.strip(),
        partner_center_id=partner_center_id,
        destination_center_name=dest_name or seller.trusted_center_name or "Paquetería por confirmar",
        package_description=package_description.strip(),
        buyer_id=buyer_id,
        buyer_name=summary_buyer_name,
        buyer_phone=summary_buyer_phone,
        buyer_zone=(first_item["buyer_zone"] if first_item else buyer_zone.strip()),
        buyer_address=(first_item["buyer_address"] if first_item else buyer_address.strip()),
        declared_content=summary_content,
        cod_on_delivery=bool(cod_on_delivery),
        cod_amount_bs=Decimal(str(cod_amount_bs or 0)),
        base_fee_bs=dec["base_fee_bs"],
        distance_fee_bs=dec["distance_fee_bs"],
        weight_volume_fee_bs=dec["weight_volume_fee_bs"],
        batch_fee_bs=dec["batch_fee_bs"],
        window_fee_bs=dec["window_fee_bs"],
        courier_fee_bs=dec["courier_fee_bs"],
        center_fee_bs=dec["center_fee_bs"],
        optional_delivery_fee_bs=dec["optional_delivery_fee_bs"],
        platform_commission_bs=dec["platform_commission_bs"],
        total_bs=dec["total_bs"],
        status="esperando_cliente" if immediate else "confirmado",
        service_mode="inmediato" if immediate else "paqueteria",
        pickup_lat=pickup_lat,
        pickup_lng=pickup_lng,
        dest_lat=dest_lat,
        dest_lng=dest_lng,
        delivery_fee_bs=delivery_fee,
        scheduled_at=scheduled_at,
    )
    db.add(req)
    db.flush()
    if credits.prepaid_mode():
        credits.consume(db, seller, credits_need, req.code)
        req.service_credits = credits_need
    for it in normalized_items:
        it_buyer_id = _upsert_buyer(it["buyer_phone"], it["buyer_name"], it["buyer_zone"], it["buyer_address"])
        db.add(
            PickupItem(
                request_id=req.id,
                buyer_id=it_buyer_id,
                buyer_name=it["buyer_name"][:120],
                buyer_phone=it["buyer_phone"][:20],
                buyer_zone=it["buyer_zone"][:80],
                buyer_address=it["buyer_address"][:240],
                declared_content=it["declared_content"][:300],
                weight_kg=it["weight_kg"],
                cod_on_delivery=it["cod_on_delivery"],
                cod_amount_bs=it["cod_amount_bs"],
            )
        )
    pickup = Pickup(request_id=req.id, status="esperando_cliente" if immediate else "pendiente_asignacion")
    db.add(pickup)
    db.commit()
    db.refresh(req)
    db.refresh(pickup)
    if immediate:
        it = normalized_items[0]
        summary = pricing.full_price_summary(
            pickup_bs=float(quote["desglose_bs"]["total"]),
            num_items=1,
            immediate=True,
            delivery_bs=float(delivery_fee),
            credits_used=credits_need if credits.prepaid_mode() else None,
            seller_name=req.seller_name or "Tu vendedor",
        )
        whatsapp.send_text(
            it["buyer_phone"],
            f"Hola {it['buyer_name']}, soy Saturna. {req.seller_name or 'Tu vendedor'} quiere enviarte "
            f"\"{it['declared_content']}\" directo a tu ubicación. {summary['texto_cliente']} "
            f"¿Confirmas el envío? Responde SÍ o NO. (Pedido {req.code})",
        )
    else:
        notify_pickup_offer(db, pickup)
    quote["paquetes_registrados"] = len(normalized_items)
    if credits.prepaid_mode():
        quote["creditos_restantes"] = credits.balance(db, seller.id)
    return req, pickup, quote


def validate_schedule(scheduled_at: datetime | None) -> None:
    """Un pedido programado debe ser para dentro de 15 minutos a 14 días (hora exacta en UTC)."""
    if scheduled_at is None:
        return
    now = utcnow()
    if scheduled_at < now + SCHEDULE_MIN_LEAD:
        raise HTTPException(422, "La fecha y hora programada debe ser al menos 15 minutos en el futuro.")
    if scheduled_at > now + SCHEDULE_MAX_AHEAD:
        raise HTTPException(422, "Solo se puede programar hasta 14 días adelante.")


def check_new_seller_limit(db: Session, seller: Seller) -> None:
    """Antifraude: un vendedor sin ningún recojo completado no puede abrir muchos pedidos a la vez."""
    limit = int(get_settings().new_seller_max_open_orders or 0)
    if limit <= 0:
        return
    rows = db.execute(
        select(Pickup.status)
        .join(PickupRequest, PickupRequest.id == Pickup.request_id)
        .where(PickupRequest.seller_id == seller.id)
    ).all()
    completed = sum(1 for (st,) in rows if st in CLOSED_PICKUP_STATES and st != "cancelado")
    open_now = sum(1 for (st,) in rows if st not in CLOSED_PICKUP_STATES)
    if completed == 0 and open_now >= limit:
        raise HTTPException(
            429,
            f"Como eres nuevo en Saturna puedes tener hasta {limit} pedidos abiertos a la vez. "
            "Cuando se complete el primero se libera el límite.",
        )


def seller_trust(db: Session, seller_id: int | None, seller_phone: str = "") -> dict:
    """Señales de confianza del vendedor para la paquetería y el repartidor (antifraude)."""
    if seller_id is None and seller_phone:
        seller_id = db.scalar(select(Seller.id).where(Seller.phone == _clean_phone(seller_phone)))
    if seller_id is None:
        return {"nivel": "nuevo", "recojos_completados": 0, "cancelados": 0, "incidentes": 0, "desde": None}
    seller = db.get(Seller, seller_id)
    rows = db.execute(
        select(Pickup.id, Pickup.status)
        .join(PickupRequest, PickupRequest.id == Pickup.request_id)
        .where(PickupRequest.seller_id == seller_id)
    ).all()
    ids = [pid for pid, _ in rows]
    completed = sum(1 for _, st in rows if st in CLOSED_PICKUP_STATES and st != "cancelado")
    cancelled = sum(1 for _, st in rows if st == "cancelado")
    from app.modules.logistics.models import LogisticsIncident

    incidents = (
        db.scalar(
            select(func.count(LogisticsIncident.id)).where(
                LogisticsIncident.order_kind == "pickup", LogisticsIncident.order_id.in_(ids or [-1])
            )
        )
        or 0
    )
    if incidents >= 2:
        level = "revisar"
    elif completed >= 5:
        level = "confiable"
    elif completed >= 1:
        level = "con_historial"
    else:
        level = "nuevo"
    return {
        "nivel": level,
        "recojos_completados": completed,
        "cancelados": cancelled,
        "incidentes": int(incidents),
        "desde": to_local(seller.created_at).strftime("%d/%m/%Y") if seller and seller.created_at else None,
        "whatsapp_verificado": True,  # solo se crea un vendedor escribiendo desde su propio WhatsApp
    }


def find_pending_immediate_for_buyer(db: Session, buyer_phone: str) -> Pickup | None:
    norm = _clean_phone(buyer_phone)
    return db.scalar(
        select(Pickup)
        .join(PickupRequest, PickupRequest.id == Pickup.request_id)
        .options(selectinload(Pickup.request))
        .where(
            PickupRequest.service_mode == "inmediato",
            PickupRequest.buyer_phone == norm,
            Pickup.status == "esperando_cliente",
        )
        .order_by(Pickup.id.desc())
    )


def buyer_answer_immediate(db: Session, pickup: Pickup, accepted: bool) -> str:
    """El cliente acepta o rechaza el precio de entrega del envío inmediato; se avisa al vendedor."""
    req = pickup.request
    if not accepted:
        pickup.status = "cancelado"
        req.status = "cancelado"
        credits.refund(db, req.seller_id, int(req.service_credits or 0), req.code)
        db.commit()
        whatsapp.send_text(
            req.seller_phone,
            f"Tu cliente {req.buyer_name} no aceptó la entrega inmediata {req.code}, así que la cancelamos. "
            "No se te cobrará nada.",
        )
        return "Entendido, cancelamos el envío. Si cambias de opinión, avísale a tu vendedor."
    pickup.status = "pendiente_asignacion"
    req.status = "confirmado"
    req.buyer_confirmed_at = utcnow()
    db.commit()
    whatsapp.send_text(
        req.seller_phone,
        f"¡Tu cliente {req.buyer_name} confirmó la entrega inmediata {req.code}! "
        "Enseguida asignamos un repartidor para recoger el paquete.",
    )
    notify_pickup_offer(db, pickup)
    return (
        f"¡Listo! Confirmaste tu entrega {req.code} por Bs {req.delivery_fee_bs:.2f}. Cuando el repartidor "
        "recoja el paquete te enviaremos un QR: muéstraselo al recibir."
    )


PAYMENT_METHODS = ("efectivo", "qr")


def record_payment(
    db: Session,
    pickup: Pickup,
    courier: Courier,
    *,
    payer: str,
    method: str,
    amount: Decimal,
    commission: Decimal = Decimal("0.00"),
) -> None:
    """Registra el cobro que hizo el repartidor (una vez por pagador y pedido)."""
    exists = db.scalar(select(OrderPayment.id).where(OrderPayment.pickup_id == pickup.id, OrderPayment.payer == payer))
    if exists is not None or amount <= 0:
        return
    req = pickup.request
    db.add(
        OrderPayment(
            pickup_id=pickup.id,
            order_code=req.code,
            payer=payer,
            payer_phone=req.seller_phone if payer == "vendedor" else req.buyer_phone,
            method=method,
            amount_bs=amount,
            commission_bs=commission,
            courier_id=courier.id,
        )
    )


def _method_label(method: str) -> str:
    return "con QR" if method == "qr" else "en efectivo"


def mark_picked_up(db: Session, pickup: Pickup, courier: Courier, method: str = "efectivo") -> dict:
    """El repartidor escaneó el QR del vendedor: el paquete pasó a su custodia y se registra el cobro del recojo."""
    req = pickup.request
    pickup.status = "recogido"
    pickup.picked_up_at = utcnow()
    record_payment(
        db,
        pickup,
        courier,
        payer="vendedor",
        method=method,
        amount=Decimal(str(req.total_bs or 0)),
        commission=Decimal(str(req.platform_commission_bs or pricing.commission_pickup_bs())),
    )
    db.commit()
    # Ahorro de WhatsApp (cada mensaje cuesta desde oct-2026): ya no se manda "el repartidor recibió tu paquete"
    # al vendedor, que está presente cuando se escanea su QR. Se le avisa solo al ingresar a la paquetería.
    if req.service_mode == "inmediato":
        dest_txt = f"{req.buyer_name}"
        if req.buyer_phone:
            intake_qr.send_handover_qr(
                db,
                pickup,
                purpose="entrega",
                phone=req.buyer_phone,
                caption=(
                    f"Tu paquete {req.code} va en camino con {courier.name}. Muestra este QR al repartidor "
                    f"cuando te lo entregue (uso único). Total a pagar: Bs {req.delivery_fee_bs:.2f}."
                ),
            )
    else:
        dest_txt = req.destination_center_name
    nxt = (
        "Ve donde el cliente y escanea el QR que te mostrará."
        if req.service_mode == "inmediato"
        else "Al llegar a la paquetería pide al encargado que genere el QR de ingreso y escanéalo."
    )
    return {
        "ok": True,
        "tipo": "recojo",
        "pickup_id": pickup.id,
        "codigo": req.code,
        "estado": pickup.status,
        "cobro": {"pagador": "vendedor", "metodo": method, "monto_bs": float(req.total_bs or 0)},
        "mensaje_repartidor": (
            f"¡Paquete recibido! Cobro al vendedor: Bs {req.total_bs:.2f} {_method_label(method)}. "
            f"Destino: {dest_txt}. {nxt}"
        ),
    }


def mark_delivered_to_buyer(db: Session, pickup: Pickup, courier: Courier, method: str = "efectivo") -> dict:
    """El repartidor escaneó el QR del cliente en el envío inmediato: entrega cerrada, cobro y comisión registrados."""
    req = pickup.request
    now = utcnow()
    record_payment(
        db,
        pickup,
        courier,
        payer="cliente",
        method=method,
        amount=Decimal(str(req.delivery_fee_bs or 0)),
        commission=pricing.immediate_delivery_commission_bs(),
    )
    pickup.status = "entregado_al_comprador"
    pickup.delivered_to_center_at = now
    existing = db.scalar(
        select(PlatformCommission).where(PlatformCommission.order_kind == "recojo", PlatformCommission.order_id == pickup.id)
    )
    if existing is None:
        db.add(
            PlatformCommission(
                tenant_id=req.tenant_id,
                order_kind="recojo",
                order_id=pickup.id,
                order_code=req.code,
                commission_bs=(req.platform_commission_bs or pricing.commission_pickup_bs())
                + pricing.immediate_delivery_commission_bs(),
                courier_fee_bs=req.courier_fee_bs,
                center_fee_bs=Decimal("0.00"),
            )
        )
    db.commit()
    whatsapp.send_text(
        req.seller_phone,
        f"¡Entregado! Tu cliente {req.buyer_name} recibió el paquete {req.code}. "
        "¿Cómo calificarías al repartidor del 1 al 5?",
    )
    return {
        "ok": True,
        "tipo": "entrega_inmediata",
        "pickup_id": pickup.id,
        "codigo": req.code,
        "estado": pickup.status,
        "cobro": {"pagador": "cliente", "metodo": method, "monto_bs": float(req.delivery_fee_bs or 0)},
        "mensaje_repartidor": (
            f"¡Entrega {req.code} confirmada! Cobro al cliente: Bs {req.delivery_fee_bs:.2f} {_method_label(method)}."
        ),
    }


def assign_pickup_courier(
    db: Session,
    pickup_id: int,
    courier_id: int,
    admin_user_id: int | None = None,
) -> Pickup:
    pickup = db.scalar(select(Pickup).options(selectinload(Pickup.request)).where(Pickup.id == pickup_id))
    if pickup is None:
        raise HTTPException(404, "Recojo no encontrado")
    if pickup.status in ("entregado_en_paqueteria", "cancelado"):
        raise HTTPException(409, "Este recojo ya está cerrado")
    courier = db.get(Courier, courier_id)
    if courier is None:
        raise HTTPException(404, "Repartidor no encontrado")
    if pickup.status == "esperando_cliente":
        raise HTTPException(409, "El cliente aún no confirmó el precio de la entrega inmediata")
    if pickup.courier_id == courier.id and pickup.status in ACTIVE_PICKUP_STATES:
        return pickup  # doble clic / reintento: no repetir los mensajes de WhatsApp
    eligible, reason = is_courier_eligible(courier)
    if not eligible:
        raise HTTPException(409, reason)

    pickup.courier_id = courier.id
    pickup.status = "repartidor_asignado"
    pickup.assigned_by = admin_user_id
    pickup.assigned_at = utcnow()
    pickup.claimed_via = "admin"
    db.commit()
    db.refresh(pickup)
    _announce_pickup_assignment(db, pickup, courier)
    return pickup


def _announce_pickup_assignment(db: Session, pickup: Pickup, courier: Courier) -> None:
    """Avisa al vendedor (con su QR de entrega) y al repartidor con todos los datos del recojo."""
    req = pickup.request
    immediate = req.service_mode == "inmediato"
    destino = f"tu cliente {req.buyer_name}" if immediate else req.destination_center_name
    if get_settings().feature_intake_qr:
        intake_qr.send_handover_qr(
            db,
            pickup,
            purpose="recojo",
            phone=req.seller_phone,
            caption=(
                f"¡Listo! Asignamos a {courier.name} ({courier.vehicle_type}) para tu recojo {req.code} "
                f"(destino: {destino}){_when_txt(req.scheduled_at)}. "
                "Cuando llegue, muéstrale este QR al entregarle el paquete (uso único) y "
                f"págale Bs {req.total_bs:.2f} en efectivo o con QR."
            ),
        )
    else:
        whatsapp.send_text(
            req.seller_phone,
            f"¡Listo! Asignamos a {courier.name} ({courier.vehicle_type}) para tu recojo {req.code}. "
            f"Destino: {destino}. Te avisaremos cuando recoja tu paquete.",
        )
    lines = [
        f"Nuevo pedido de RECOJO #{pickup.id} ({req.code}): recoge en {req.pickup_address} ({req.pickup_zone}), "
        f"vendedor {req.seller_name} ({req.seller_phone}), {req.num_items} paquete(s)."
    ]
    if link := maps_link(req.pickup_lat, req.pickup_lng):
        lines.append(f"📍 Ubicación del vendedor: {link}")
    if immediate:
        lines.append(f"Entrega DIRECTA a {req.buyer_name} ({req.buyer_phone}).")
        if link_d := maps_link(req.dest_lat, req.dest_lng):
            lines.append(f"📍 Ubicación del cliente: {link_d}")
        lines.append(f"Cobra al vendedor Bs {req.total_bs:.2f} al recoger y al cliente Bs {req.delivery_fee_bs:.2f} al entregar.")
        lines.append("Pasos: 1) escanea el QR del vendedor al recoger, 2) escanea el QR del cliente al entregar.")
    else:
        lines.append(f"Cobra al vendedor Bs {req.total_bs:.2f} (efectivo o QR) al recoger.")
        lines.append(f"Llevar a: {req.destination_center_name}.")
        center = intake_qr.resolve_destination_tenant(db, req.destination_center_name)
        if center is not None and (link_c := maps_link(center.latitude, center.longitude) or center.maps_url):
            lines.append(f"📍 Ubicación de la paquetería: {link_c}")
        lines.append(
            "Pasos: 1) escanea el QR del vendedor al recoger, 2) en la paquetería pide al encargado que genere "
            "el QR de ingreso y escanéalo."
        )
    if req.scheduled_at is not None:
        lines.insert(1, f"🗓️ PROGRAMADO para {to_local(req.scheduled_at).strftime('%d/%m/%Y %H:%M')}: llega a esa hora.")
    lines.append(f"Escanea los QR y mira tu pedido aquí: {courier_portal_link(courier.phone)}")
    whatsapp.send_text(courier.phone, "\n".join(lines))


def create_delivery_order(
    db: Session,
    *,
    buyer_phone: str,
    buyer_name: str,
    delivery_address: str,
    delivery_zone: str = "Centro",
    vehicle_type: str = "moto",
    extra_km: float = 0.0,
    is_night: bool | None = None,
    package_id: int | None = None,
    package_code: str = "",
    center_fee_bs: Decimal = Decimal("0.00"),
    tenant_id: int | None = None,
    scheduled_at: datetime | None = None,
) -> tuple[DeliveryRequest, Delivery, dict]:
    validate_schedule(scheduled_at)
    norm = _clean_phone(buyer_phone)
    pkg: Package | None = None
    if package_id is not None:
        pkg = db.get(Package, package_id)
    elif package_code.strip():
        pkg = db.scalar(select(Package).where(Package.code == package_code.strip().upper()))

    effective_tenant_id = tenant_id
    effective_center_fee = Decimal(str(center_fee_bs or 0))
    if pkg is not None:
        if pkg.state in ("ENTREGADO", "DEVUELTO"):
            raise HTTPException(409, "Ese paquete ya fue entregado o devuelto")
        effective_tenant_id = pkg.tenant_id
        tenant = db.get(Tenant, pkg.tenant_id)
        if tenant is not None and effective_center_fee == 0:
            fees = pkgs.compute_fees(tenant, pkg)
            effective_center_fee = Decimal(str(fees["total"]))
        if not buyer_name.strip():
            buyer_name = pkg.buyer_name

    quote = pricing.quote_delivery(
        vehicle_type=vehicle_type,
        zone=delivery_zone,
        extra_km=extra_km,
        is_night=is_night,
        center_fee_bs=effective_center_fee,
    )
    dec = quote["_decimals"]
    req = DeliveryRequest(
        code=_gen_code(db, DeliveryRequest, "ENT"),
        tenant_id=effective_tenant_id,
        package_id=pkg.id if pkg else None,
        buyer_phone=norm,
        buyer_name=buyer_name.strip(),
        delivery_address=delivery_address.strip(),
        delivery_zone=delivery_zone.strip() or "Centro",
        vehicle_type=quote["vehiculo"],
        extra_km=quote["km_adicionales"],
        is_night=quote["horario_nocturno"],
        base_fee_bs=dec["base_fee_bs"],
        distance_fee_bs=dec["distance_fee_bs"],
        night_fee_bs=dec["night_fee_bs"],
        courier_fee_bs=dec["courier_fee_bs"],
        center_fee_bs=dec["center_fee_bs"],
        platform_commission_bs=dec["platform_commission_bs"],
        total_bs=dec["total_bs"],
        status="confirmado",
        scheduled_at=scheduled_at,
    )
    db.add(req)
    db.flush()
    delivery = Delivery(
        request_id=req.id,
        package_id=pkg.id if pkg else None,
        status="pendiente_asignacion",
    )
    db.add(delivery)
    if pkg is not None:
        pkgs.add_event(
            db,
            pkg.id,
            "ENTREGA_SOLICITADA",
            f"Cliente solicitó entrega a domicilio ({req.code}) en {req.delivery_zone}.",
            None,
        )
    db.commit()
    db.refresh(req)
    db.refresh(delivery)
    notify_delivery_offer(db, delivery)
    return req, delivery, quote


def assign_delivery_courier(
    db: Session,
    delivery_id: int,
    courier_id: int,
    admin_user_id: int | None = None,
) -> Delivery:
    delivery = db.scalar(select(Delivery).options(selectinload(Delivery.request)).where(Delivery.id == delivery_id))
    if delivery is None:
        raise HTTPException(404, "Entrega no encontrada")
    if delivery.status in ("entregado", "cancelado"):
        raise HTTPException(409, "Esta entrega ya está cerrada")
    courier = db.get(Courier, courier_id)
    if courier is None:
        raise HTTPException(404, "Repartidor no encontrado")
    eligible, reason = is_courier_eligible(courier)
    if not eligible:
        raise HTTPException(409, reason)

    delivery.courier_id = courier.id
    delivery.status = "asignado"
    delivery.assigned_by = admin_user_id
    delivery.assigned_at = utcnow()
    delivery.claimed_via = "admin"
    db.commit()
    db.refresh(delivery)
    _announce_delivery_assignment(db, delivery, courier)
    return delivery


def _announce_delivery_assignment(db: Session, delivery: Delivery, courier: Courier) -> None:
    req = delivery.request
    whatsapp.send_text(
        req.buyer_phone,
        f"¡Asignamos repartidor para tu entrega {req.code}! {courier.name} ({courier.vehicle_type}) "
        "recogerá tu paquete y te lo llevará a domicilio. Ten listo tu QR de un solo uso para validar la entrega.",
    )
    whatsapp.send_text(
        courier.phone,
        f"Nuevo pedido de ENTREGA #{delivery.id} ({req.code}): entrega en {req.delivery_address} "
        f"({req.delivery_zone}), cliente {req.buyer_name or 'Cliente'} ({req.buyer_phone}). "
        "Recuerda enviar foto al retirar y escanear el QR del cliente al entregar.\n"
        f"Mira el estado de tu pedido y escanea el QR del cliente aquí: {courier_portal_link(courier.phone)}"
        + (f"\n🗓️ PROGRAMADA para {to_local(req.scheduled_at).strftime('%d/%m/%Y %H:%M')}." if req.scheduled_at else ""),
    )


# ---------------------------------------------------------------------------------------------------------------
# Toma de pedidos por el repartidor: el pedido queda "disponible" y el PRIMER repartidor que lo acepta se lo lleva.
# La central (admin) puede seguir asignando a mano como respaldo (p. ej. en la demo o si nadie lo toma).
# ---------------------------------------------------------------------------------------------------------------


def _when_txt(dt: datetime | None) -> str:
    return f", programado para el {to_local(dt).strftime('%d/%m/%Y a las %H:%M')}" if dt else ""


def _offer_visible_from(scheduled_at: datetime | None) -> datetime | None:
    if scheduled_at is None:
        return None
    return scheduled_at - timedelta(minutes=int(get_settings().scheduled_offer_lead_minutes or 0))


def _active_orders(db: Session, courier_id: int) -> int:
    p = db.scalar(
        select(func.count(Pickup.id)).where(Pickup.courier_id == courier_id, Pickup.status.in_(ACTIVE_PICKUP_STATES))
    )
    d = db.scalar(
        select(func.count(Delivery.id)).where(
            Delivery.courier_id == courier_id, Delivery.status.in_(ACTIVE_DELIVERY_STATES)
        )
    )
    return int(p or 0) + int(d or 0)


def _pickup_offer(db: Session, pk: Pickup) -> dict:
    req = pk.request
    return {
        "tipo": "recojo",
        "id": pk.id,
        "codigo": req.code,
        "modo_servicio": req.service_mode,
        "zona_recojo": req.pickup_zone,
        "destino": req.destination_center_name if req.service_mode != "inmediato" else "Cliente (entrega directa)",
        "paquetes": req.num_items,
        "peso_kg": req.weight_kg,
        "ganancia_bs": float((req.courier_fee_bs or 0) + (req.delivery_fee_bs or 0)),
        "programado_para": to_local(req.scheduled_at).strftime("%d/%m/%Y %H:%M") if req.scheduled_at else None,
        "confianza_vendedor": seller_trust(db, req.seller_id)["nivel"],
        "publicado": to_local(req.buyer_confirmed_at or req.created_at).strftime("%H:%M"),
    }


def _delivery_offer(dl: Delivery) -> dict:
    req = dl.request
    return {
        "tipo": "entrega",
        "id": dl.id,
        "codigo": req.code,
        "modo_servicio": "domicilio",
        "zona_recojo": "Paquetería",
        "destino": f"Cliente en {req.delivery_zone}",
        "paquetes": 1,
        "peso_kg": None,
        "ganancia_bs": float(req.courier_fee_bs or 0),
        "programado_para": to_local(req.scheduled_at).strftime("%d/%m/%Y %H:%M") if req.scheduled_at else None,
        "confianza_vendedor": None,
        "publicado": to_local(req.created_at).strftime("%H:%M"),
    }


def list_offers(db: Session, courier: Courier) -> dict:
    """Pedidos sin repartidor que este repartidor puede tomar. Sin teléfonos ni direcciones hasta tomarlo."""
    now = utcnow()
    pickups = db.scalars(
        select(Pickup)
        .join(PickupRequest, PickupRequest.id == Pickup.request_id)
        .options(selectinload(Pickup.request))
        .where(Pickup.status == "pendiente_asignacion", Pickup.courier_id.is_(None), PickupRequest.status == "confirmado")
        .order_by(func.coalesce(PickupRequest.scheduled_at, PickupRequest.created_at))
        .limit(50)
    ).all()
    deliveries = db.scalars(
        select(Delivery)
        .options(selectinload(Delivery.request))
        .where(Delivery.status == "pendiente_asignacion", Delivery.courier_id.is_(None))
        .order_by(Delivery.id)
        .limit(50)
    ).all()
    offers, upcoming = [], []
    for pk in pickups:
        vf = _offer_visible_from(pk.request.scheduled_at)
        (offers if vf is None or vf <= now else upcoming).append(_pickup_offer(db, pk))
    for dl in deliveries:
        vf = _offer_visible_from(dl.request.scheduled_at)
        (offers if vf is None or vf <= now else upcoming).append(_delivery_offer(dl))
    eligible, reason = is_courier_eligible(courier)
    max_active = int(get_settings().courier_max_active_orders)
    active = _active_orders(db, courier.id)
    return {
        "disponibles": offers,
        "programados_proximos": upcoming,
        "puedo_tomar": eligible and active < max_active,
        "motivo": reason if not eligible else (
            f"Ya tienes {active} pedidos activos (máximo {max_active}). Termina uno para tomar otro."
            if active >= max_active
            else ""
        ),
    }


def _check_can_claim(db: Session, courier: Courier) -> None:
    eligible, reason = is_courier_eligible(courier)
    if not eligible:
        raise HTTPException(409, reason)
    max_active = int(get_settings().courier_max_active_orders)
    if _active_orders(db, courier.id) >= max_active:
        raise HTTPException(409, f"Ya tienes {max_active} pedidos activos. Termina uno para tomar otro.")


def claim_pickup(db: Session, pickup_id: int, courier: Courier) -> Pickup:
    """El repartidor toma un recojo disponible. Si dos lo intentan a la vez, solo el primero lo consigue."""
    _check_can_claim(db, courier)
    pk = db.scalar(select(Pickup).options(selectinload(Pickup.request)).where(Pickup.id == pickup_id))
    if pk is None:
        raise HTTPException(404, "Recojo no encontrado")
    vf = _offer_visible_from(pk.request.scheduled_at)
    if vf is not None and vf > utcnow():
        desde = to_local(vf).strftime("%d/%m a las %H:%M")
        raise HTTPException(409, f"Este recojo programado se puede tomar desde el {desde}.")
    now = utcnow()
    res = db.execute(
        update(Pickup)
        .where(Pickup.id == pickup_id, Pickup.status == "pendiente_asignacion", Pickup.courier_id.is_(None))
        .values(courier_id=courier.id, status="repartidor_asignado", assigned_at=now, claimed_via="repartidor")
    )
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Otro repartidor ya tomó este pedido.")
    db.commit()
    pk = db.scalar(select(Pickup).options(selectinload(Pickup.request)).where(Pickup.id == pickup_id))
    _announce_pickup_assignment(db, pk, courier)
    return pk


def claim_delivery(db: Session, delivery_id: int, courier: Courier) -> Delivery:
    _check_can_claim(db, courier)
    dl = db.scalar(select(Delivery).options(selectinload(Delivery.request)).where(Delivery.id == delivery_id))
    if dl is None:
        raise HTTPException(404, "Entrega no encontrada")
    vf = _offer_visible_from(dl.request.scheduled_at)
    if vf is not None and vf > utcnow():
        raise HTTPException(409, "Esta entrega programada todavía no se puede tomar.")
    res = db.execute(
        update(Delivery)
        .where(Delivery.id == delivery_id, Delivery.status == "pendiente_asignacion", Delivery.courier_id.is_(None))
        .values(courier_id=courier.id, status="asignado", assigned_at=utcnow(), claimed_via="repartidor")
    )
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Otro repartidor ya tomó esta entrega.")
    db.commit()
    dl = db.scalar(select(Delivery).options(selectinload(Delivery.request)).where(Delivery.id == delivery_id))
    _announce_delivery_assignment(db, dl, courier)
    return dl


def _notify_couriers(db: Session, zone: str, text: str) -> int:
    """Avisa a pocos repartidores activos (prioriza su zona). Cada aviso cuesta un mensaje de WhatsApp."""
    n = int(get_settings().offer_notify_couriers or 0)
    if n <= 0:
        return 0
    couriers = db.scalars(select(Courier).where(Courier.status == "activo").order_by(Courier.avg_rating.desc())).all()
    zone_norm = (zone or "").strip().lower()
    couriers = sorted(
        couriers,
        key=lambda c: 0 if zone_norm and any(zone_norm in str(z).lower() for z in (c.zones or [])) else 1,
    )
    sent = 0
    for c in couriers:
        if sent >= n:
            break
        ok, _ = is_courier_eligible(c)
        if not ok or _active_orders(db, c.id) >= int(get_settings().courier_max_active_orders):
            continue
        whatsapp.send_text(c.phone, f"{text}\nEl primero que lo toma se lo lleva: {courier_portal_link(c.phone)}")
        sent += 1
    return sent


def notify_pickup_offer(db: Session, pickup: Pickup) -> int:
    if pickup.status != "pendiente_asignacion":
        return 0
    req = pickup.request
    dest = "entrega directa al cliente" if req.service_mode == "inmediato" else req.destination_center_name
    ganancia = (req.courier_fee_bs or 0) + (req.delivery_fee_bs or 0)
    return _notify_couriers(
        db,
        req.pickup_zone,
        f"🛵 Pedido disponible {req.code}: recojo en {req.pickup_zone} → {dest}, {req.num_items} paquete(s), "
        f"ganas Bs {ganancia:.2f}{_when_txt(req.scheduled_at)}.",
    )


def notify_delivery_offer(db: Session, delivery: Delivery) -> int:
    req = delivery.request
    return _notify_couriers(
        db,
        req.delivery_zone,
        f"🛵 Entrega disponible {req.code} a {req.delivery_zone}, ganas Bs {req.courier_fee_bs:.2f}"
        f"{_when_txt(req.scheduled_at)}.",
    )


def record_transfer_evidence(
    db: Session,
    *,
    order_kind: str,
    order_id: int,
    courier_phone: str,
    stage: str,
    media_ref: str,
    caption: str = "",
) -> dict:
    norm = _clean_phone(courier_phone)
    courier = db.scalar(select(Courier).where(Courier.phone == norm))
    if courier is None:
        raise HTTPException(404, "Repartidor no encontrado")

    now = utcnow()
    if order_kind == "pickup":
        order = db.scalar(select(Pickup).options(selectinload(Pickup.request)).where(Pickup.id == order_id))
        if order is None:
            raise HTTPException(404, "Recojo no encontrado")
        if order.courier_id != courier.id:
            raise HTTPException(403, "No estás asignado a este recojo")
        if stage not in ("vendedor_repartidor", "repartidor_paqueteria"):
            raise HTTPException(422, "Etapa de evidencia inválida para recojo")
        ev = TransferEvidence(
            order_kind="pickup",
            order_id=order.id,
            courier_id=courier.id,
            stage=stage,
            media_ref=media_ref.strip(),
            caption=caption.strip(),
        )
        db.add(ev)
        if stage == "vendedor_repartidor":
            order.status = "recogido"
            order.picked_up_at = now
            whatsapp.send_text(
                order.request.seller_phone,
                f"Confirmado: {courier.name} ya recogió tu paquete ({order.request.code}) con foto de evidencia "
                f"y va rumbo a {order.request.destination_center_name}.",
            )
        elif stage == "repartidor_paqueteria":
            if get_settings().feature_intake_qr and order.intake_qr_validated_at is None:
                order.status = "en_transito_a_paqueteria"
                db.commit()
                return {
                    "ok": True,
                    "evidence_id": ev.id,
                    "order_kind": "pickup",
                    "order_id": order.id,
                    "codigo": order.request.code,
                    "estado": order.status,
                    "etapa": stage,
                    "requiere_qr_ingreso": True,
                    "mensaje": (
                        "Foto registrada, pero el ingreso aún NO está confirmado: pide al encargado de la paquetería "
                        "que genere el QR de ingreso y escanéalo desde tu portal."
                    ),
                }
            order.status = "entregado_en_paqueteria"
            order.delivered_to_center_at = now
            existing_comm = db.scalar(
                select(PlatformCommission).where(
                    PlatformCommission.order_kind == "recojo",
                    PlatformCommission.order_id == order.id,
                )
            )
            if existing_comm is None:
                db.add(
                    PlatformCommission(
                        tenant_id=order.request.tenant_id,
                        order_kind="recojo",
                        order_id=order.id,
                        order_code=order.request.code,
                        commission_bs=order.request.platform_commission_bs or pricing.commission_pickup_bs(),
                        courier_fee_bs=order.request.courier_fee_bs,
                        center_fee_bs=order.request.center_fee_bs,
                    )
                )
            whatsapp.send_text(
                order.request.seller_phone,
                f"¡Entregado! Tu paquete ({order.request.code}) ya fue dejado en "
                f"{order.request.destination_center_name} con foto de respaldo. "
                "¿Cómo calificarías al repartidor del 1 al 5?",
            )
        db.commit()
        return {
            "ok": True,
            "evidence_id": ev.id,
            "order_kind": "pickup",
            "order_id": order.id,
            "codigo": order.request.code,
            "estado": order.status,
            "etapa": stage,
        }

    order_d = db.scalar(select(Delivery).options(selectinload(Delivery.request)).where(Delivery.id == order_id))
    if order_d is None:
        raise HTTPException(404, "Entrega no encontrada")
    if order_d.courier_id != courier.id:
        raise HTTPException(403, "No estás asignado a esta entrega")
    if stage not in ("paqueteria_repartidor", "repartidor_cliente"):
        raise HTTPException(422, "Etapa de evidencia inválida para entrega")
    ev = TransferEvidence(
        order_kind="delivery",
        order_id=order_d.id,
        courier_id=courier.id,
        stage=stage,
        media_ref=media_ref.strip(),
        caption=caption.strip(),
    )
    db.add(ev)
    if stage == "paqueteria_repartidor" and order_d.status == "asignado":
        order_d.status = "en_camino"
        order_d.picked_from_center_at = now
        whatsapp.send_text(
            order_d.request.buyer_phone,
            f"Tu paquete ({order_d.request.code}) ya está en camino con {courier.name}. "
            "Ten a mano tu QR de un solo uso para cuando llegue.",
        )
    db.commit()
    return {
        "ok": True,
        "evidence_id": ev.id,
        "order_kind": "delivery",
        "order_id": order_d.id,
        "codigo": order_d.request.code,
        "estado": order_d.status,
        "etapa": stage,
    }


def rate_courier(
    db: Session,
    *,
    order_kind: str,
    order_id: int,
    rater_phone: str,
    stars: int,
    comment: str = "",
) -> dict:
    norm = _clean_phone(rater_phone)
    if stars < 1 or stars > 5:
        raise HTTPException(422, "La calificación debe ser de 1 a 5 estrellas")

    if order_kind == "pickup":
        order = db.scalar(select(Pickup).options(selectinload(Pickup.request)).where(Pickup.id == order_id))
        if order is None or order.courier_id is None:
            raise HTTPException(404, "Recojo o repartidor no encontrado")
        if order.request.seller_phone != norm:
            raise HTTPException(403, "Solo el vendedor de este recojo puede calificar")
        courier_id = order.courier_id
    else:
        order_d = db.scalar(select(Delivery).options(selectinload(Delivery.request)).where(Delivery.id == order_id))
        if order_d is None or order_d.courier_id is None:
            raise HTTPException(404, "Entrega o repartidor no encontrado")
        if order_d.request.buyer_phone != norm:
            raise HTTPException(403, "Solo el cliente de esta entrega puede calificar")
        courier_id = order_d.courier_id

    dup = db.scalar(
        select(CourierRating.id).where(
            CourierRating.order_kind == order_kind,
            CourierRating.order_id == order_id,
            CourierRating.rater_phone == norm,
        )
    )
    if dup is not None:
        raise HTTPException(409, "Ya calificaste este pedido")

    db.add(
        CourierRating(
            courier_id=courier_id,
            order_kind=order_kind,
            order_id=order_id,
            rater_phone=norm,
            stars=stars,
            comment=comment.strip(),
        )
    )
    db.flush()

    avg_val, count_val = db.execute(
        select(func.avg(CourierRating.stars), func.count(CourierRating.id)).where(
            CourierRating.courier_id == courier_id
        )
    ).one()
    courier = db.get(Courier, courier_id)
    assert courier is not None
    courier.avg_rating = round(float(avg_val or 5.0), 2)
    courier.rating_count = int(count_val or 0)
    blocked = False
    if courier.avg_rating < RATING_MIN_AVG:
        courier.blocked_until = utcnow() + timedelta(days=RATING_BLOCK_DAYS)
        blocked = True
    db.commit()
    return {
        "ok": True,
        "courier_id": courier.id,
        "repartidor": courier.name,
        "estrellas": stars,
        "promedio_actual": courier.avg_rating,
        "total_calificaciones": courier.rating_count,
        "bloqueado_7_dias": blocked,
    }


def get_courier_orders(db: Session, courier_phone: str) -> dict:
    """Devuelve pedidos del repartidor ocultando datos de contacto tras finalizar la entrega."""
    norm = _clean_phone(courier_phone)
    courier = db.scalar(select(Courier).where(Courier.phone == norm))
    if courier is None:
        return {"error": "No estás registrado como repartidor."}

    pickups = db.scalars(
        select(Pickup)
        .options(selectinload(Pickup.request))
        .where(Pickup.courier_id == courier.id)
        .order_by(Pickup.id.desc())
        .limit(10)
    ).all()
    deliveries = db.scalars(
        select(Delivery)
        .options(selectinload(Delivery.request))
        .where(Delivery.courier_id == courier.id)
        .order_by(Delivery.id.desc())
        .limit(10)
    ).all()

    pickup_items = []
    for p in pickups:
        active = p.status in ACTIVE_PICKUP_STATES
        pickup_items.append(
            {
                "id": p.id,
                "codigo": p.request.code,
                "estado": p.status,
                "zona": p.request.pickup_zone,
                "destino_paqueteria": p.request.destination_center_name,
                "direccion_recojo": p.request.pickup_address if active else "[oculto tras cierre]",
                "contacto_nombre": p.request.seller_name if active else "[oculto tras cierre]",
                "contacto_telefono": p.request.seller_phone if active else "[oculto tras cierre]",
                "tarifa_repartidor_bs": float(p.request.courier_fee_bs),
                "modo_servicio": p.request.service_mode,
                "cobrar_vendedor_bs": float(p.request.total_bs or 0),
                "cobrar_cliente_bs": float(p.request.delivery_fee_bs or 0),
                "mapa_recojo": maps_link(p.request.pickup_lat, p.request.pickup_lng) if active else "",
                "mapa_destino": _destination_map(db, p.request) if active else "",
            }
        )

    delivery_items = []
    for d in deliveries:
        active = d.status in ACTIVE_DELIVERY_STATES
        delivery_items.append(
            {
                "id": d.id,
                "codigo": d.request.code,
                "estado": d.status,
                "zona": d.request.delivery_zone,
                "direccion_entrega": d.request.delivery_address if active else "[oculto tras entrega]",
                "contacto_nombre": (d.request.buyer_name or "Cliente") if active else "[oculto tras entrega]",
                "contacto_telefono": d.request.buyer_phone if active else "[oculto tras entrega]",
                "tarifa_repartidor_bs": float(d.request.courier_fee_bs),
            }
        )

    return {
        "repartidor": courier.name,
        "estado_cuenta": courier.status,
        "promedio": courier.avg_rating,
        "recojos": pickup_items,
        "entregas": delivery_items,
        "link_portal": courier_portal_link(courier.phone),
    }


def get_order_status(db: Session, *, code: str = "", phone: str = "") -> dict:
    clean = (code or "").strip().upper()
    if clean.startswith("REC-"):
        req = db.scalar(select(PickupRequest).where(PickupRequest.code == clean))
        if req is None:
            return {"error": "No encontré ese pedido de recojo."}
        pickup = db.scalar(select(Pickup).options(selectinload(Pickup.courier)).where(Pickup.request_id == req.id))
        return {
            "tipo": "recojo",
            "id": pickup.id if pickup else None,
            "codigo": req.code,
            "estado": pickup.status if pickup else req.status,
            "zona": req.pickup_zone,
            "paqueteria_destino": req.destination_center_name,
            "repartidor": pickup.courier.name if (pickup and pickup.courier) else "Pendiente de asignación",
            "total_bs": float(req.total_bs),
        }
    if clean.startswith("ENT-"):
        req_d = db.scalar(select(DeliveryRequest).where(DeliveryRequest.code == clean))
        if req_d is None:
            return {"error": "No encontré ese pedido de entrega."}
        delivery = db.scalar(
            select(Delivery).options(selectinload(Delivery.courier)).where(Delivery.request_id == req_d.id)
        )
        return {
            "tipo": "entrega",
            "id": delivery.id if delivery else None,
            "codigo": req_d.code,
            "estado": delivery.status if delivery else req_d.status,
            "zona": req_d.delivery_zone,
            "vehiculo": req_d.vehicle_type,
            "repartidor": delivery.courier.name if (delivery and delivery.courier) else "Pendiente de asignación",
            "metodo_validacion": delivery.validation_method if delivery else "",
            "total_bs": float(req_d.total_bs),
        }

    # Búsqueda por teléfono si no dio código
    if phone:
        norm = _clean_phone(phone)
        latest_d = db.scalar(
            select(Delivery)
            .join(DeliveryRequest, DeliveryRequest.id == Delivery.request_id)
            .options(selectinload(Delivery.request), selectinload(Delivery.courier))
            .where(DeliveryRequest.buyer_phone == norm)
            .order_by(Delivery.id.desc())
        )
        if latest_d is not None:
            return {
                "tipo": "entrega",
                "id": latest_d.id,
                "codigo": latest_d.request.code,
                "estado": latest_d.status,
                "zona": latest_d.request.delivery_zone,
                "repartidor": latest_d.courier.name if latest_d.courier else "Pendiente de asignación",
                "total_bs": float(latest_d.request.total_bs),
            }
        latest_p = db.scalar(
            select(Pickup)
            .join(PickupRequest, PickupRequest.id == Pickup.request_id)
            .options(selectinload(Pickup.request), selectinload(Pickup.courier))
            .where(PickupRequest.seller_phone == norm)
            .order_by(Pickup.id.desc())
        )
        if latest_p is not None:
            return {
                "tipo": "recojo",
                "id": latest_p.id,
                "codigo": latest_p.request.code,
                "estado": latest_p.status,
                "paqueteria_destino": latest_p.request.destination_center_name,
                "repartidor": latest_p.courier.name if latest_p.courier else "Pendiente de asignación",
                "total_bs": float(latest_p.request.total_bs),
            }
    return {"error": "No encontré pedidos de recojo ni entrega con esos datos."}


def run_demo_60s(db: Session, tenant: Tenant, admin_user_id: int | None = None) -> dict:
    """Ejecuta de extremo a extremo el guión de demostración de 60 segundos para feria."""
    demo_buyer_phone = "59178880001"
    demo_courier_phone = "59179990001"

    # 1) Asegura repartidor verificado
    courier = db.scalar(select(Courier).where(Courier.phone == demo_courier_phone))
    if courier is None:
        courier = register_courier(
            db,
            phone=demo_courier_phone,
            name="Carlos Quispe (Demo Moto)",
            vehicle_type="moto",
            zones=["Centro", "Miraflores", "Sopocachi", "San Pedro", "San Jorge"],
            accepted_liability=True,
            ci_media_ref="demo-ci-ok",
            rejap_media_ref="demo-rejap-ok",
            vehicle_media_ref="demo-moto-ok",
        )
    if courier.status != "activo" or courier.blocked_until is not None:
        courier = set_courier_status(db, courier.id, status="activo", admin_user_id=admin_user_id, unblock=True)

    # 2) Paquete llega a paquetería (flujo existente) + emisión de QR de uso único
    pkg = Package(
        tenant_id=tenant.id,
        code=pkgs.generate_code(db),
        buyer_phone=demo_buyer_phone,
        buyer_name="Lucía Mendoza (Demo Feria)",
        sender="Tienda TikTok La Paz",
        description="Caja pequeña 1.2 kg",
        shelf_location="D1-01",
        state="NOTIFICADO",
        custody_deadline=utcnow() + timedelta(days=tenant.custody_days),
    )
    db.add(pkg)
    db.flush()
    pkgs.add_event(db, pkg.id, "REGISTRO", "Paquete recibido para demo 60s", admin_user_id)
    db.commit()
    token, _ = qr_service.issue_token(db, tenant, pkg, admin_user_id)

    # 3) Cliente solicita entrega a domicilio -> IA cotiza -> se asigna repartidor
    req, delivery, quote = create_delivery_order(
        db,
        buyer_phone=demo_buyer_phone,
        buyer_name=pkg.buyer_name,
        delivery_address="Av. 20 de Octubre 2450, Sopocachi",
        delivery_zone="Sopocachi",
        vehicle_type="moto",
        extra_km=0.0,
        is_night=False,
        package_id=pkg.id,
        tenant_id=tenant.id,
    )
    assign_delivery_courier(db, delivery.id, courier.id, admin_user_id=admin_user_id)
    record_transfer_evidence(
        db,
        order_kind="delivery",
        order_id=delivery.id,
        courier_phone=courier.phone,
        stage="paqueteria_repartidor",
        media_ref="demo-foto-retiro-paqueteria",
        caption="Retiro en paquetería para entrega",
    )

    # 4) Repartidor llega, escanea QR del cliente -> entrega registrada, QR invalidado, Bs 3 comisión
    validation = qr_delivery.validate_qr_for_delivery(
        db,
        delivery_id=delivery.id,
        courier_phone=courier.phone,
        token=token,
    )
    return {
        "ok": True,
        "pasos": [
            f"1. Paquete {pkg.code} recibido en {tenant.name} y QR de uso único emitido.",
            "2. IA notificó llegada con opción de retiro en mostrador o entrega a domicilio.",
            f"3. Cliente pidió entrega a domicilio ({req.code}) en Sopocachi (moto): Bs {quote['desglose_bs']['total']:.2f}.",
            f"4. Repartidor {courier.name} asignado y paquete retirado con foto de evidencia.",
            f"5. Repartidor escaneó el QR del cliente: {validation.get('mensaje')}",
            f"6. Comisión de plataforma registrada por separado: Bs {validation.get('comision_plataforma_bs', 3.0):.2f}.",
        ],
        "package_code": pkg.code,
        "delivery_code": req.code,
        "delivery_id": delivery.id,
        "desglose_bs": quote["desglose_bs"],
        "validacion_qr": validation,
    }


def payments_summary(db: Session, courier_id: int | None = None, since=None) -> dict:
    """Totales cobrados por método (para el repartidor: lo que debe rendir; para el superadmin: caja del día)."""
    stmt = select(OrderPayment)
    if courier_id is not None:
        stmt = stmt.where(OrderPayment.courier_id == courier_id)
    if since is not None:
        stmt = stmt.where(OrderPayment.created_at >= since)
    rows = db.scalars(stmt.order_by(OrderPayment.id.desc())).all()
    efectivo = sum(float(r.amount_bs) for r in rows if r.method == "efectivo")
    qr = sum(float(r.amount_bs) for r in rows if r.method == "qr")
    return {
        "efectivo_bs": round(efectivo, 2),
        "qr_bs": round(qr, 2),
        "total_bs": round(efectivo + qr, 2),
        "cantidad": len(rows),
        "ultimos": [
            {
                "codigo": r.order_code,
                "pagador": r.payer,
                "metodo": r.method,
                "monto_bs": float(r.amount_bs),
                "fecha": r.created_at,
            }
            for r in rows[:20]
        ],
    }
