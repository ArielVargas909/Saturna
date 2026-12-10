"""Herramientas conversacionales aditivas para primera milla (recojo), última milla (entrega),
repartidores, validación QR/PIN y directorio curado de paqueterías aliadas.

Todas las herramientas están protegidas por feature flags y verifican el rol/teléfono
desde el objeto Ctx del servidor (nunca confían en datos no autorizados del prompt).
"""
import json
import re
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import get_settings
from app.core.timeutil import parse_pickup_datetime_utc, to_local, utcnow
from app.modules.ai_agent import state_machine
from app.modules.logistics import credits, pricing, qr_delivery
from app.modules.logistics import partners as partners_svc
from app.modules.logistics import service as log_svc
from app.modules.logistics.models import Courier, Delivery, DeliveryRequest, Pickup, PickupRequest, Seller

COURIER_APPLY_RE = re.compile(
    r"(quiero ser (?:repartidor|deliver[iy]|courier|motorizado)|"
    r"ser (?:repartidor|deliver[iy]|courier|motorizado)|"
    r"postul\w*.*(?:repartidor|deliver[iy]|motorizado)|"
    r"trabaj\w*.*(?:repartidor|deliver[iy]|motorizado)|"
    r"(?:registr\w*|inscrib\w*|unir\w*|sumar\w*|aplicar|formulario|requisitos?|informaci[oó]n|link|enlace)"
    r"\W+(?:\w+\W+){0,4}?(?:como |de |para )?(?:ser )?(?:repartidor|deliver[iy]|motorizado)(?:es)?\b)",
    re.I,
)
CREDITS_RE = re.compile(r"\bcr[eé]ditos?\b|recargar|recarga\b|mi saldo|cu[aá]ntos env[ií]os me quedan", re.I)
LOCATION_RE = re.compile(r"\[UBICACION lat=(-?\d+(?:\.\d+)?) lng=(-?\d+(?:\.\d+)?)\]")
LATLNG_RE = re.compile(r"(-?\d{1,2}\.\d+)\s*[,; ]\s*(-?\d{1,3}\.\d+)")


def parse_latlng(value) -> tuple[float, float] | tuple[None, None]:
    """Acepta '[UBICACION lat=.. lng=..]', 'lat,lng' o un enlace de Google Maps con coordenadas."""
    text = str(value or "")
    m = LOCATION_RE.search(text) or LATLNG_RE.search(text)
    if not m:
        return None, None
    lat, lng = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None, None
    return lat, lng
LOGISTICS_INTENT_RE = re.compile(
    r"(recojo a domicilio|solicitar recojo|cotizar recojo|soy vendedor|registrarme como vendedor|"
    r"quiero enviar|mandar (?:un |unos |\d+ )?paquete|enviar (?:un |unos |\d+ )?paquete|"
    r"quiero ser (?:repartidor|deliver[iy])|soy repartidor|registrarme como repartidor|deliver[iy]|"
    r"entrega a domicilio|env[ií]o a domicilio|manden a mi casa|lleven a mi casa|que me lo traigan|"
    r"paqueter[ií]a aliada|recomienda.*paqueter|correos de bolivia|"
    r"cu[aá]nto gana la plataforma|cu[aá]nto es de paqueter[ií]a|comisi[oó]n|"
    r"\bREC-[A-Z0-9]{6}\b|\bENT-[A-Z0-9]{6}\b|pin de respaldo|calificar repartidor)",
    re.I,
)
SENSITIVE_PLATFORM_RE = re.compile(
    r"(cu[aá]nto gana la plataforma|cu[aá]nto ganas|tu comisi[oó]n|comisi[oó]n de la plataforma|ingresos de la plataforma)",
    re.I,
)
SENSITIVE_CENTER_RE = re.compile(
    r"(cu[aá]nto es de paqueter[ií]a|desglose.*paqueter|cu[aá]nto cobra la paqueter[ií]a)",
    re.I,
)

ORDER_CODE_RE = re.compile(r"\b(?:REC|ENT)-[A-Z0-9]{6}\b", re.I)
PIN_RE = re.compile(r"\b(\d{6})\b")
STARS_RE = re.compile(r"\b([1-5])\s*(?:estrellas?|pts?|puntos?|/5)?\b", re.I)
PHOTO_MARKER_RE = re.compile(r"\[FOTO_WHATSAPP media_id=([^\]]+)\]")


def _to_bool(val, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if val is None or val == "":
        return default
    return str(val).strip().lower() in ("1", "true", "si", "sí", "yes", "s")


def _to_float(val, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _to_int(val, default: int = 1) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _to_dec(val) -> Decimal:
    try:
        return Decimal(str(val or "0"))
    except Exception:
        return Decimal("0.00")


def any_logistics_enabled() -> bool:
    s = get_settings()
    return any(
        (
            s.feature_first_mile_pickup,
            s.feature_last_mile_delivery,
            s.feature_couriers,
            s.feature_partner_directory,
        )
    )


def courier_application_reply(db, phone: str) -> str:
    """Falla 1: guía al postulante al formulario configurable sin crear registros en base de datos."""
    existing = db.scalar(select(Courier).where(Courier.phone == phone))
    if existing is not None:
        if existing.status == "pendiente_verificacion":
            return "Tu postulación está en revisión, te avisamos cuando esté aprobada."
        if existing.status == "activo":
            return "Ya estás aprobado y activo como repartidor en Saturna. Escríbeme si quieres ver tus pedidos asignados."
        return "Tu cuenta de repartidor se encuentra suspendida temporalmente. Contacta a soporte para revisión."
    return (
        f"¡Gracias por tu interés! Para postularte como repartidor, llena este formulario: "
        f"{log_svc.courier_form_short_link()} . "
        "Ahí nos cuentas tus datos y subes tu carnet, tu certificado de antecedentes y la foto de tu vehículo. "
        "Cuando lo envíes, quedas en revisión y te avisamos por aquí si eres aprobado."
    )


def _seller_has_recent_gps(ctx) -> bool:
    """True si el vendedor ya compartió su ubicación en un pedido anterior (no se la volvemos a exigir para cotizar)."""
    if getattr(ctx, "db", None) is None:
        return False
    last = ctx.db.scalar(
        select(PickupRequest.id)
        .where(PickupRequest.seller_phone == ctx.phone, PickupRequest.pickup_lat.is_not(None))
        .limit(1)
    )
    return last is not None


def cotizar_recojo(
    ctx,
    tipo_vendedor: str = "",
    zona: str = "",
    km_adicionales: float = 0.0,
    peso_kg: float | None = None,
    voluminoso: bool = False,
    num_articulos: int = 1,
    ventana_restringida: bool = False,
    tarifa_paqueteria_bs: float = 0.0,
    entrega_opcional_bs: float = 0.0,
    modo_servicio: str = "paqueteria",
    ubicacion_recojo: str = "",
    ubicacion_cliente: str = "",
) -> dict:
    s = get_settings()
    if not s.feature_first_mile_pickup:
        return {"error": "El servicio de recojo a domicilio no está habilitado por ahora."}
    p_lat, p_lng = parse_latlng(ubicacion_recojo)
    d_lat, d_lng = parse_latlng(ubicacion_cliente)
    immediate = (modo_servicio or "").strip().lower() == "inmediato"
    if immediate:
        if p_lat is None:
            return {
                "error": "Para cotizar el envío inmediato compárteme tu ubicación GPS (📎 > Ubicación) desde donde recogemos.",
                "campo_faltante": "ubicacion_recojo",
            }
        if d_lat is None:
            return {
                "error": "Ahora necesito la ubicación GPS de tu cliente (📎 > Ubicación, marca su casa en el mapa).",
                "campo_faltante": "ubicacion_cliente",
            }
    # Con el modelo de IA (bot real) exigimos el GPS antes de cotizar; el agente offline cotiza por zona
    if getattr(ctx, "llm_mode", False) and p_lat is None and not _seller_has_recent_gps(ctx):
        return {
            "error": (
                "Antes de cotizar, compárteme tu ubicación GPS (📎 > Ubicación) para que el repartidor llegue "
                "exacto al recojo."
            ),
            "campo_faltante": "ubicacion_recojo",
        }
    if s.state_machine_enabled:
        if not (zona or "").strip() and p_lat is None:
            return {
                "error": "Compárteme tu ubicación GPS (📎 > Ubicación) o tu zona en La Paz para cotizarte el recojo.",
                "campo_faltante": "ubicacion_recojo",
            }
        if not (tipo_vendedor or "").strip():
            return {
                "error": "Me falta saber si recogemos en local comercial o domicilio particular para cotizarte.",
                "campo_faltante": "tipo_vendedor",
            }
    if limit_msg := pricing.check_pickup_limits(
        num_items=_to_int(num_articulos, 1), extra_km=_to_float(km_adicionales, 0.0), weight_kg=_to_float(peso_kg, 1.0)
    ):
        return {"error": limit_msg}
    # La tarifa de la paquetería NO se suma: el vendedor paga exactamente lo cotizado aquí al confirmar
    q = pricing.quote_pickup(
        seller_type=tipo_vendedor or "domicilio_particular",
        zone=zona or "Centro",
        extra_km=_to_float(km_adicionales, 0.0),
        weight_kg=_to_float(peso_kg, 1.0),
        oversized=_to_bool(voluminoso, False),
        num_items=_to_int(num_articulos, 1),
        restricted_window=_to_bool(ventana_restringida, False),
    )
    # RBAC: vendedor/cliente SOLO recibe el total (jamás comisión ni desglose de paquetería)
    out = {
        "total_bs": q["desglose_bs"]["total"],
        "moneda": "Bs",
        "zona": q["zona"],
        "tipo_vendedor": q["tipo_vendedor"],
        "cantidad_articulos": q["cantidad_articulos"],
        "nota": "Muestra solo el total del servicio completo en tono boliviano natural, sin desglose interno.",
    }
    if credits.prepaid_mode():
        need = credits.credits_needed(_to_int(num_articulos, 1), immediate)
        seller = ctx.db.scalar(select(Seller).where(Seller.phone == ctx.phone))
        have = None
        if seller is not None:
            credits.ensure_welcome(ctx.db, seller)
            ctx.db.commit()
            have = credits.balance(ctx.db, seller.id)
        out.update(
            {
                "creditos_que_usa": need,
                "creditos_disponibles": have if have is not None else get_settings().welcome_credits,
                "tarifa_servicio_saturna_bs": round(need * get_settings().credit_price_bs, 2),
                "nota": (
                    "Di el total_bs (lo que paga al repartidor al recoger) y que la tarifa de servicio de Saturna "
                    "se descuenta de sus créditos prepagados (creditos_que_usa de creditos_disponibles). "
                    "Sin desglose interno."
                ),
            }
        )
    if immediate:
        dq = pricing.quote_immediate_delivery(p_lat, p_lng, d_lat, d_lng)
        out.update(
            {
                "modo_servicio": "inmediato",
                "precio_recojo_vendedor_bs": out["total_bs"],
                "precio_entrega_cliente_bs": dq["total_bs"],
                "distancia_km": dq["distancia_km"],
            }
        )
    seller_row = ctx.db.scalar(select(Seller).where(Seller.phone == ctx.phone))
    summary = pricing.full_price_summary(
        pickup_bs=out["total_bs"],
        num_items=_to_int(num_articulos, 1),
        immediate=immediate,
        delivery_bs=out.get("precio_entrega_cliente_bs"),
        credits_used=out.get("creditos_que_usa"),
        credits_left=(
            max(0, out["creditos_disponibles"] - out["creditos_que_usa"]) if "creditos_que_usa" in out else None
        ),
        seller_name=(seller_row.name if seller_row else ""),
    )
    out["precio_total"] = summary
    out["desglose_para_vendedor"] = summary["texto_vendedor"]
    out["nota"] = (
        "Muéstrale al vendedor EXACTAMENTE el texto desglose_para_vendedor (precio total del envío completo: "
        "recojo + servicio Saturna en créditos + entrega, quién paga cada parte y cuánto sale por paquete). "
        "No inventes ni sumes otros montos. "
        + (
            "A su cliente le escribiremos con el precio total y lo que él paga (la entrega) para que confirme. "
            if immediate
            else ""
        )
        + "Pide su confirmación antes de crear el pedido."
    )
    return out


def cotizar_entrega(
    ctx,
    vehiculo: str = "moto",
    zona: str = "",
    km_adicionales: float = 0.0,
    nocturno: str = "",
    tarifa_paqueteria_bs: float = 0.0,
) -> dict:
    s = get_settings()
    if not s.feature_last_mile_delivery:
        return {"error": "El servicio de entrega a domicilio no está habilitado por ahora."}
    if s.state_machine_enabled and not (zona or "").strip():
        return {
            "error": "Me falta tu dirección y zona en La Paz para cotizarte la entrega a domicilio, ¿a dónde te lo llevamos?",
            "campo_faltante": "zona",
        }
    is_night = None if str(nocturno).strip() == "" else _to_bool(nocturno)
    q = pricing.quote_delivery(
        vehicle_type=vehiculo or "moto",
        zone=zona or "Centro",
        extra_km=_to_float(km_adicionales, 0.0),
        is_night=is_night,
        center_fee_bs=_to_dec(tarifa_paqueteria_bs),
    )
    # RBAC: cliente final SOLO recibe el total de entrega (jamás comisiones ni tarifas internas)
    return {
        "total_bs": q["desglose_bs"]["total"],
        "moneda": "Bs",
        "vehiculo": q["vehiculo"],
        "zona": q["zona"],
        "horario_nocturno": q["horario_nocturno"],
        "nota": "Muestra solo el total de la entrega a domicilio, sin desglosar comisiones ni paquetería.",
    }


def recomendar_paqueteria(ctx, zona: str = "", peso_kg: float = 1.0, nombre_consulta: str = "") -> dict:
    if not get_settings().feature_partner_directory:
        return {"error": "El directorio de paqueterías aliadas no está habilitado por ahora."}
    return partners_svc.recommend_partners(
        ctx.db,
        zone=zona,
        weight_kg=_to_float(peso_kg, 1.0),
        requested_name=nombre_consulta,
    )


def registrar_vendedor(
    ctx,
    nombre: str = "",
    direccion: str = "",
    zona: str = "Centro",
    tipo_vendedor: str = "domicilio_particular",
    paqueteria_confianza: str = "",
) -> dict:
    if not get_settings().feature_first_mile_pickup:
        return {"error": "El registro de vendedores no está habilitado por ahora."}
    if not (nombre or "").strip():
        return {"error": "Necesito tu nombre para registrarte como vendedor."}
    try:
        s = log_svc.register_seller(
            ctx.db,
            phone=ctx.phone,
            name=nombre,
            address=direccion,
            zone=zona,
            seller_type=tipo_vendedor,
            trusted_center_name=paqueteria_confianza,
            tenant_id=ctx.tenant_id or ctx.tenant_scope,
        )
    except HTTPException as exc:
        return {"error": str(exc.detail)}
    return {
        "ok": True,
        "vendedor_id": s.id,
        "nombre": s.name,
        "direccion": s.address,
        "zona": s.zone,
        "tipo": s.seller_type,
        "paqueteria_confianza": s.trusted_center_name,
    }


def crear_pedido_recojo(
    ctx,
    nombre_vendedor: str = "",
    direccion_recojo: str = "",
    zona: str = "Centro",
    tipo_vendedor: str = "domicilio_particular",
    km_adicionales: float = 0.0,
    peso_kg: float = 1.0,
    voluminoso: bool = False,
    num_articulos: int = 1,
    ventana_restringida: bool = False,
    horario: str = "",
    paqueteria_destino: str = "",
    partner_center_id: str = "",
    descripcion: str = "",
    comprador_nombre: str = "",
    comprador_telefono: str = "",
    comprador_zona: str = "",
    comprador_direccion: str = "",
    contenido: str = "",
    cobro_destino: bool = False,
    monto_cobro_destino_bs: float = 0.0,
    paquetes: list | str | None = None,
    tarifa_paqueteria_bs: float = 0.0,
    modo_servicio: str = "paqueteria",
    ubicacion_recojo: str = "",
    ubicacion_cliente: str = "",
    fecha_hora_programada: str = "",
) -> dict:
    if not get_settings().feature_first_mile_pickup:
        return {"error": "El servicio de recojo a domicilio no está habilitado por ahora."}
    scheduled_at = None
    has_clock = re.search(r"\d{1,2}(:\d{2})?\s*(am|pm|hrs?|horas)|\d{1,2}:\d{2}", horario or "", re.I)
    if (fecha_hora_programada or "").strip() or has_clock:
        when = parse_pickup_datetime_utc(horario or "", iso_hint=fecha_hora_programada or "")
        if when is not None and when > utcnow() + log_svc.SCHEDULE_MIN_LEAD:
            scheduled_at = when
    p_lat, p_lng = parse_latlng(ubicacion_recojo) if ubicacion_recojo else parse_latlng(direccion_recojo)
    d_lat, d_lng = parse_latlng(ubicacion_cliente)
    immediate = (modo_servicio or "").strip().lower() == "inmediato"
    if not (direccion_recojo or "").strip() and p_lat is None:
        return {
            "error": "Compárteme tu ubicación GPS (📎 > Ubicación) para que el repartidor llegue exacto al recojo.",
            "campo_faltante": "ubicacion_recojo",
        }
    if not (direccion_recojo or "").strip() or LOCATION_RE.search(direccion_recojo or ""):
        direccion_recojo = "Ubicación GPS compartida"
    if not immediate and not (paqueteria_destino or "").strip() and not str(partner_center_id or "").strip():
        seller = ctx.db.scalar(select(Seller).where(Seller.phone == ctx.phone))
        if seller is None or not (seller.trusted_center_name or "").strip():
            return {
                "error": "¿A qué paquetería llevamos tus paquetes? Dime el nombre o te recomiendo una aliada.",
                "campo_faltante": "paqueteria_destino",
            }
    parsed_items: list[dict] = []
    if isinstance(paquetes, str) and paquetes.strip():
        try:
            loaded = json.loads(paquetes)
            if isinstance(loaded, list):
                parsed_items = [x for x in loaded if isinstance(x, dict)]
        except ValueError:
            parsed_items = []
    elif isinstance(paquetes, list):
        parsed_items = [x for x in paquetes if isinstance(x, dict)]

    pid = _to_int(partner_center_id, 0) if str(partner_center_id or "").strip() else None
    try:
        req, pickup, quote = log_svc.create_pickup_order(
            ctx.db,
            seller_phone=ctx.phone,
            seller_name=nombre_vendedor or "Vendedor",
            seller_type=tipo_vendedor,
            pickup_address=direccion_recojo,
            pickup_zone=zona,
            extra_km=_to_float(km_adicionales, 0.0),
            weight_kg=_to_float(peso_kg, 1.0),
            oversized=_to_bool(voluminoso, False),
            num_items=max(_to_int(num_articulos, 1), len(parsed_items) or 1),
            restricted_window=_to_bool(ventana_restringida, False),
            time_window=horario,
            partner_center_id=pid,
            destination_center_name=paqueteria_destino,
            package_description=descripcion,
            buyer_name=comprador_nombre,
            buyer_phone=comprador_telefono,
            buyer_zone=comprador_zona,
            buyer_address=comprador_direccion,
            declared_content=contenido or descripcion,
            items=parsed_items,
            tenant_id=ctx.tenant_id or ctx.tenant_scope,
            service_mode="inmediato" if immediate else "paqueteria",
            pickup_lat=p_lat,
            pickup_lng=p_lng,
            dest_lat=d_lat,
            dest_lng=d_lng,
            scheduled_at=scheduled_at,
        )
    except HTTPException as exc:
        return {"error": str(exc.detail)}
    out = {
        "ok": True,
        "pickup_id": pickup.id,
        "codigo": req.code,
        "estado": pickup.status,
        "paqueteria_destino": req.destination_center_name,
        "paquetes_registrados": quote.get("paquetes_registrados", req.num_items),
        "total_bs": quote["desglose_bs"]["total"],
        "nota": (
            "Usa EXACTAMENTE este total_bs (es el mismo de la cotización). Enseguida asignamos un repartidor; "
            "cuando se asigne, el vendedor recibirá un QR para mostrárselo al entregarle el paquete."
        ),
    }
    if req.scheduled_at is not None:
        out["programado_para"] = to_local(req.scheduled_at).strftime("%d/%m/%Y %H:%M")
    if credits.prepaid_mode():
        out["creditos_usados"] = quote.get("creditos_saturna", 0)
        out["creditos_restantes"] = quote.get("creditos_restantes")
    if immediate:
        out["modo_servicio"] = "inmediato"
        out["precio_entrega_cliente_bs"] = float(req.delivery_fee_bs)
        out["nota"] = (
            "Recojo registrado. Ya le escribimos al cliente con el precio total y lo que él paga (la entrega); "
            "cuando confirme, asignamos repartidor y le avisamos al vendedor. Aún NO está confirmado por el cliente."
        )
    summary = pricing.full_price_summary(
        pickup_bs=out["total_bs"],
        num_items=int(out["paquetes_registrados"] or 1),
        immediate=immediate,
        delivery_bs=out.get("precio_entrega_cliente_bs"),
        credits_used=out.get("creditos_usados") if credits.prepaid_mode() else None,
        credits_left=out.get("creditos_restantes"),
        seller_name=req.seller_name or "",
    )
    out["precio_total"] = summary
    out["desglose_para_vendedor"] = summary["texto_vendedor"]
    out["nota"] += " Incluye en tu confirmación el texto desglose_para_vendedor tal cual."
    return out


def crear_pedido_entrega(
    ctx,
    direccion_entrega: str = "",
    zona: str = "Centro",
    vehiculo: str = "moto",
    km_adicionales: float = 0.0,
    nocturno: str = "",
    codigo_paquete: str = "",
    nombre_cliente: str = "",
) -> dict:
    if not get_settings().feature_last_mile_delivery:
        return {"error": "El servicio de entrega a domicilio no está habilitado por ahora."}
    if not (direccion_entrega or "").strip():
        return {"error": "Necesito tu dirección de entrega en La Paz para confirmar el pedido."}
    is_night = None if str(nocturno).strip() == "" else _to_bool(nocturno)
    try:
        req, delivery, quote = log_svc.create_delivery_order(
            ctx.db,
            buyer_phone=ctx.phone,
            buyer_name=nombre_cliente,
            delivery_address=direccion_entrega,
            delivery_zone=zona,
            vehicle_type=vehiculo,
            extra_km=_to_float(km_adicionales, 0.0),
            is_night=is_night,
            package_code=codigo_paquete or ctx.last_package_code,
            tenant_id=ctx.tenant_id or ctx.tenant_scope,
        )
    except HTTPException as exc:
        return {"error": str(exc.detail)}
    return {
        "ok": True,
        "delivery_id": delivery.id,
        "codigo": req.code,
        "estado": delivery.status,
        "vehiculo": req.vehicle_type,
        "total_bs": quote["desglose_bs"]["total"],
        "nota": "Entrega a domicilio confirmada. Ten listo tu QR de uso único cuando llegue el repartidor.",
    }


def asignar_repartidor(ctx, tipo_pedido: str = "delivery", pedido_id: int = 0, repartidor_id: int = 0) -> dict:
    if ctx.role != "owner":
        return {"error": "Solo el administrador puede asignar repartidores."}
    pid = _to_int(pedido_id, 0)
    cid = _to_int(repartidor_id, 0)
    if pid <= 0 or cid <= 0:
        return {"error": "Indica el ID del pedido y el ID del repartidor."}
    try:
        if tipo_pedido == "pickup":
            p = log_svc.assign_pickup_courier(ctx.db, pid, cid, admin_user_id=ctx.user_id)
            return {"ok": True, "tipo": "pickup", "pedido_id": p.id, "estado": p.status}
        d = log_svc.assign_delivery_courier(ctx.db, pid, cid, admin_user_id=ctx.user_id)
        return {"ok": True, "tipo": "delivery", "pedido_id": d.id, "estado": d.status}
    except HTTPException as exc:
        return {"error": str(exc.detail)}


def registrar_repartidor(
    ctx,
    nombre: str = "",
    vehiculo: str = "moto",
    zonas: str = "Centro",
    acepta_responsabilidad: bool = False,
    foto_ci: str = "",
    foto_rejap: str = "",
    foto_vehiculo: str = "",
) -> dict:
    if not get_settings().feature_couriers:
        return {"error": "El registro de repartidores no está habilitado por ahora."}
    if not (nombre or "").strip():
        return {"error": "Indícame tu nombre completo para iniciar tu registro de repartidor."}
    zone_list = [z.strip() for z in re.split(r"[,;/]+", zonas or "Centro") if z.strip()] or ["Centro"]
    try:
        c = log_svc.register_courier(
            ctx.db,
            phone=ctx.phone,
            name=nombre,
            vehicle_type=vehiculo,
            zones=zone_list,
            accepted_liability=_to_bool(acepta_responsabilidad, False),
            ci_media_ref=foto_ci,
            rejap_media_ref=foto_rejap,
            vehicle_media_ref=foto_vehiculo,
        )
    except HTTPException as exc:
        return {"error": str(exc.detail)}
    missing = [
        d
        for d in ("ci", "rejap", "vehiculo")
        if not any(doc.doc_type == d for doc in c.documents)
    ]
    return {
        "ok": True,
        "repartidor_id": c.id,
        "estado": c.status,
        "vehiculo": c.vehicle_type,
        "zonas": c.zones,
        "acepto_responsabilidad": c.accepted_liability,
        "documentos_faltantes": missing,
        "nota": (
            "Tu cuenta queda en estado pendiente de verificación hasta que un administrador revise tus documentos."
        ),
    }


def adjuntar_documento_repartidor(ctx, tipo_documento: str = "", media_ref: str = "") -> dict:
    if not get_settings().feature_couriers or ctx.role != "courier":
        return {"error": "Esta acción es solo para repartidores registrados."}
    try:
        doc = log_svc.attach_courier_document(ctx.db, ctx.phone, tipo_documento, media_ref)
    except HTTPException as exc:
        return {"error": str(exc.detail)}
    return {"ok": True, "documento_id": doc.id, "tipo": doc.doc_type}


def ver_mi_pedido_asignado(ctx) -> dict:
    if not get_settings().feature_couriers or ctx.role != "courier":
        return {"error": "Solo un repartidor puede consultar sus pedidos asignados."}
    return log_svc.get_courier_orders(ctx.db, ctx.phone)


def solicitar_qr_ingreso(ctx, pedido_id: int = 0) -> dict:
    """El bot ya NO genera QR para el repartidor: lo genera la paquetería y él lo escanea desde su portal."""
    return {
        "ok": False,
        "instruccion": (
            "El QR de ingreso lo genera el encargado de la paquetería cuando llegas. Pídeselo y escanéalo "
            f"desde tu portal: {log_svc.courier_portal_link(ctx.phone)}"
        ),
    }


def validar_qr(ctx, token: str = "", delivery_id: int = 0) -> dict:
    if not get_settings().feature_last_mile_delivery or ctx.role != "courier":
        return {"error": "Solo el repartidor asignado puede validar el QR de entrega a domicilio."}
    did = _to_int(delivery_id, 0)
    if did <= 0:
        courier = ctx.db.scalar(select(Courier).where(Courier.phone == ctx.phone))
        if courier is not None:
            active_d = ctx.db.scalar(
                select(Delivery)
                .where(Delivery.courier_id == courier.id, Delivery.status.in_(log_svc.ACTIVE_DELIVERY_STATES))
                .order_by(Delivery.id.desc())
            )
            if active_d is not None:
                did = active_d.id
    if did <= 0:
        return {"error": "No encontré una entrega activa asignada a tu número."}
    res = qr_delivery.validate_qr_for_delivery(ctx.db, delivery_id=did, courier_phone=ctx.phone, token=token)
    res.pop("comision_plataforma_bs", None)
    return res


def generar_pin_respaldo(ctx, delivery_id: int = 0) -> dict:
    if not get_settings().feature_last_mile_delivery:
        return {"error": "La entrega a domicilio no está habilitada por ahora."}
    did = _to_int(delivery_id, 0)
    if did <= 0:
        active_d = ctx.db.scalar(
            select(Delivery)
            .join(DeliveryRequest, DeliveryRequest.id == Delivery.request_id)
            .where(DeliveryRequest.buyer_phone == ctx.phone, Delivery.status != "entregado")
            .order_by(Delivery.id.desc())
        )
        if active_d is not None:
            did = active_d.id
    if did <= 0:
        return {"error": "No encontré una entrega a domicilio activa para tu número."}
    return qr_delivery.generate_backup_pin(ctx.db, delivery_id=did, buyer_phone=ctx.phone)


def validar_pin(ctx, pin: str = "", delivery_id: int = 0) -> dict:
    if not get_settings().feature_last_mile_delivery or ctx.role != "courier":
        return {"error": "Solo el repartidor asignado puede validar el PIN de respaldo."}
    did = _to_int(delivery_id, 0)
    if did <= 0:
        courier = ctx.db.scalar(select(Courier).where(Courier.phone == ctx.phone))
        if courier is not None:
            active_d = ctx.db.scalar(
                select(Delivery)
                .where(Delivery.courier_id == courier.id, Delivery.status.in_(log_svc.ACTIVE_DELIVERY_STATES))
                .order_by(Delivery.id.desc())
            )
            if active_d is not None:
                did = active_d.id
    if did <= 0:
        return {"error": "No encontré una entrega activa asignada a tu número."}
    res = qr_delivery.validate_pin_for_delivery(ctx.db, delivery_id=did, courier_phone=ctx.phone, pin=pin)
    res.pop("comision_plataforma_bs", None)
    return res


def registrar_evidencia(
    ctx,
    tipo_pedido: str = "delivery",
    pedido_id: int = 0,
    etapa: str = "",
    media_ref: str = "",
    nota: str = "",
) -> dict:
    if not get_settings().feature_couriers or ctx.role != "courier":
        return {"error": "Solo el repartidor asignado puede registrar fotos de evidencia."}
    pid = _to_int(pedido_id, 0)
    courier = ctx.db.scalar(select(Courier).where(Courier.phone == ctx.phone))
    if courier is None:
        return {"error": "No estás registrado como repartidor."}
    if pid <= 0:
        if tipo_pedido == "pickup":
            p = ctx.db.scalar(
                select(Pickup)
                .where(Pickup.courier_id == courier.id, Pickup.status.in_(log_svc.ACTIVE_PICKUP_STATES))
                .order_by(Pickup.id.desc())
            )
            pid = p.id if p else 0
        else:
            d = ctx.db.scalar(
                select(Delivery)
                .where(Delivery.courier_id == courier.id, Delivery.status.in_(log_svc.ACTIVE_DELIVERY_STATES))
                .order_by(Delivery.id.desc())
            )
            pid = d.id if d else 0
    if pid <= 0:
        return {"error": "No encontré un pedido activo asignado a tu cuenta."}
    try:
        return log_svc.record_transfer_evidence(
            ctx.db,
            order_kind="pickup" if tipo_pedido == "pickup" else "delivery",
            order_id=pid,
            courier_phone=ctx.phone,
            stage=etapa,
            media_ref=media_ref or "foto-whatsapp",
            caption=nota,
        )
    except HTTPException as exc:
        return {"error": str(exc.detail)}


def calificar_repartidor(
    ctx,
    estrellas: int = 5,
    tipo_pedido: str = "delivery",
    pedido_id: int = 0,
    comentario: str = "",
) -> dict:
    if not get_settings().feature_couriers:
        return {"error": "El módulo de calificaciones no está habilitado por ahora."}
    pid = _to_int(pedido_id, 0)
    kind = "pickup" if tipo_pedido == "pickup" else "delivery"
    if pid <= 0:
        if kind == "delivery":
            d = ctx.db.scalar(
                select(Delivery)
                .join(DeliveryRequest, DeliveryRequest.id == Delivery.request_id)
                .where(DeliveryRequest.buyer_phone == ctx.phone, Delivery.courier_id.is_not(None))
                .order_by(Delivery.id.desc())
            )
            if d is not None:
                pid = d.id
        if pid <= 0:
            p = ctx.db.scalar(
                select(Pickup)
                .join(PickupRequest, PickupRequest.id == Pickup.request_id)
                .where(PickupRequest.seller_phone == ctx.phone, Pickup.courier_id.is_not(None))
                .order_by(Pickup.id.desc())
            )
            if p is not None:
                kind = "pickup"
                pid = p.id
    if pid <= 0:
        return {"error": "No encontré un pedido con repartidor asignado para calificar."}
    try:
        return log_svc.rate_courier(
            ctx.db,
            order_kind=kind,
            order_id=pid,
            rater_phone=ctx.phone,
            stars=_to_int(estrellas, 5),
            comment=comentario,
        )
    except HTTPException as exc:
        return {"error": str(exc.detail)}


def consultar_creditos(ctx) -> dict:
    """Saldo de créditos prepagados del vendedor y cómo recargar."""
    if not credits.prepaid_mode():
        return {"error": "Por ahora no usamos créditos: pagas el servicio al repartidor al recoger."}
    seller = ctx.db.scalar(select(Seller).where(Seller.phone == ctx.phone))
    if seller is None:
        return {
            "creditos_disponibles": get_settings().welcome_credits,
            "nota": "Aún no tienes pedidos: al hacer el primero te regalamos estos créditos de prueba.",
            "paquetes_a_la_venta": credits.packs(),
        }
    out = credits.seller_summary(ctx.db, seller)
    ctx.db.commit()
    return out


def consultar_estado(ctx, codigo: str = "") -> dict:
    return log_svc.get_order_status(ctx.db, code=codigo, phone=ctx.phone)


LOGISTICS_REGISTRY = {
    f.__name__: f
    for f in (
        cotizar_recojo,
        cotizar_entrega,
        recomendar_paqueteria,
        crear_pedido_recojo,
        crear_pedido_entrega,
        asignar_repartidor,
        validar_qr,
        generar_pin_respaldo,
        validar_pin,
        registrar_evidencia,
        calificar_repartidor,
        consultar_estado,
        registrar_vendedor,
        registrar_repartidor,
        adjuntar_documento_repartidor,
        ver_mi_pedido_asignado,
        solicitar_qr_ingreso,
        consultar_creditos,
    )
}

LOGISTICS_SCHEMAS = {
    "consultar_creditos": (
        "Muestra cuántos créditos prepagados (envíos) le quedan al vendedor y cómo recargar.",
        {"type": "object", "properties": {}},
    ),
    "cotizar_recojo": (
        "Cotiza un recojo a domicilio del vendedor en La Paz con desglose completo en Bs.",
        {
            "type": "object",
            "properties": {
                "tipo_vendedor": {"type": "string", "enum": ["local_comercial", "domicilio_particular"]},
                "zona": {"type": "string"},
                "km_adicionales": {"type": "number"},
                "peso_kg": {"type": "number"},
                "voluminoso": {"type": "boolean"},
                "num_articulos": {"type": "integer"},
                "ventana_restringida": {"type": "boolean"},
                "modo_servicio": {
                    "type": "string",
                    "enum": ["paqueteria", "inmediato"],
                    "description": "paqueteria (lo dejamos en una paquetería) o inmediato (directo del vendedor al cliente).",
                },
                "ubicacion_recojo": {"type": "string", "description": "'lat,lng' de la ubicación GPS del vendedor."},
                "ubicacion_cliente": {"type": "string", "description": "'lat,lng' del cliente (solo envío inmediato)."},
            },
        },
    ),
    "cotizar_entrega": (
        "Cotiza una entrega a domicilio al cliente final (moto Bs 12 / bici Bs 10 + recargos + Bs 3 comisión).",
        {
            "type": "object",
            "properties": {
                "vehiculo": {"type": "string", "enum": ["moto", "bici"]},
                "zona": {"type": "string"},
                "km_adicionales": {"type": "number"},
                "nocturno": {"type": "boolean"},
                "tarifa_paqueteria_bs": {"type": "number"},
            },
        },
    ),
    "recomendar_paqueteria": (
        "Consulta SOLO el directorio curado de paqueterías aliadas por zona y peso (nunca inventa precios).",
        {
            "type": "object",
            "properties": {
                "zona": {"type": "string"},
                "peso_kg": {"type": "number"},
                "nombre_consulta": {"type": "string"},
            },
        },
    ),
    "registrar_vendedor": (
        "Registra o actualiza datos del vendedor (nombre, dirección, zona, local o domicilio).",
        {
            "type": "object",
            "properties": {
                "nombre": {"type": "string"},
                "direccion": {"type": "string"},
                "zona": {"type": "string"},
                "tipo_vendedor": {"type": "string", "enum": ["local_comercial", "domicilio_particular"]},
                "paqueteria_confianza": {"type": "string"},
            },
            "required": ["nombre"],
        },
    ),
    "crear_pedido_recojo": (
        "Confirma un pedido de recojo del vendedor (usa los mismos datos con los que cotizaste).",
        {
            "type": "object",
            "properties": {
                "nombre_vendedor": {"type": "string"},
                "direccion_recojo": {"type": "string", "description": "Referencia de la dirección (opcional si hay GPS)."},
                "ubicacion_recojo": {"type": "string", "description": "'lat,lng' de la ubicación GPS del vendedor."},
                "zona": {"type": "string"},
                "tipo_vendedor": {"type": "string", "enum": ["local_comercial", "domicilio_particular"]},
                "km_adicionales": {"type": "number"},
                "num_articulos": {"type": "integer"},
                "horario": {"type": "string"},
                "fecha_hora_programada": {
                    "type": "string",
                    "description": "Si el vendedor pide una fecha y hora EXACTA: 'AAAA-MM-DD HH:MM' en hora de Bolivia. "
                    "Vacío = lo antes posible.",
                },
                "modo_servicio": {"type": "string", "enum": ["paqueteria", "inmediato"]},
                "paqueteria_destino": {
                    "type": "string",
                    "description": "Nombre EXACTO de la paquetería elegida (obligatorio si modo_servicio=paqueteria).",
                },
                "partner_center_id": {"type": "integer", "description": "id de la aliada si salió de recomendar_paqueteria."},
                "ubicacion_cliente": {"type": "string", "description": "'lat,lng' del cliente (solo envío inmediato)."},
                "paquetes": {
                    "type": "array",
                    "description": "Un elemento por cliente: SOLO nombre, teléfono y qué contiene el paquete.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "comprador_nombre": {"type": "string"},
                            "comprador_telefono": {"type": "string"},
                            "contenido": {
                                "type": "string",
                                "description": "Qué contiene el paquete, tal como lo dijo el vendedor (ej. 'una camisa').",
                            },
                        },
                        "required": ["comprador_nombre", "comprador_telefono", "contenido"],
                    },
                },
            },
            "required": ["paquetes"],
        },
    ),
    "crear_pedido_entrega": (
        "Confirma un pedido de entrega a domicilio al cliente final tras mostrarle el desglose completo.",
        {
            "type": "object",
            "properties": {
                "direccion_entrega": {"type": "string"},
                "zona": {"type": "string"},
                "vehiculo": {"type": "string", "enum": ["moto", "bici"]},
                "km_adicionales": {"type": "number"},
                "nocturno": {"type": "boolean"},
                "codigo_paquete": {"type": "string"},
                "nombre_cliente": {"type": "string"},
            },
            "required": ["direccion_entrega"],
        },
    ),
    "asignar_repartidor": (
        "Asigna manualmente un repartidor aprobado a un pedido de recojo o entrega (solo admin).",
        {
            "type": "object",
            "properties": {
                "tipo_pedido": {"type": "string", "enum": ["pickup", "delivery"]},
                "pedido_id": {"type": "integer"},
                "repartidor_id": {"type": "integer"},
            },
            "required": ["tipo_pedido", "pedido_id", "repartidor_id"],
        },
    ),
    "validar_qr": (
        "Valida el QR de uso único del cliente enviado por el repartidor asignado y cierra la entrega.",
        {
            "type": "object",
            "properties": {
                "token": {"type": "string"},
                "delivery_id": {"type": "integer"},
            },
            "required": ["token"],
        },
    ),
    "generar_pin_respaldo": (
        "Genera un PIN de respaldo de 6 dígitos de un solo uso si el cliente no tiene su QR.",
        {"type": "object", "properties": {"delivery_id": {"type": "integer"}}},
    ),
    "validar_pin": (
        "Valida el PIN de 6 dígitos dictado por el cliente al repartidor asignado y cierra la entrega.",
        {
            "type": "object",
            "properties": {
                "pin": {"type": "string"},
                "delivery_id": {"type": "integer"},
            },
            "required": ["pin"],
        },
    ),
    "registrar_evidencia": (
        "Registra foto de evidencia de transferencia y avanza el estado del pedido asignado al repartidor.",
        {
            "type": "object",
            "properties": {
                "tipo_pedido": {"type": "string", "enum": ["pickup", "delivery"]},
                "pedido_id": {"type": "integer"},
                "etapa": {
                    "type": "string",
                    "enum": [
                        "vendedor_repartidor",
                        "repartidor_paqueteria",
                        "paqueteria_repartidor",
                        "repartidor_cliente",
                    ],
                },
                "media_ref": {"type": "string"},
                "nota": {"type": "string"},
            },
            "required": ["etapa", "media_ref"],
        },
    ),
    "calificar_repartidor": (
        "Registra calificación de 1 a 5 estrellas del vendedor o cliente al repartidor.",
        {
            "type": "object",
            "properties": {
                "estrellas": {"type": "integer"},
                "tipo_pedido": {"type": "string", "enum": ["pickup", "delivery"]},
                "pedido_id": {"type": "integer"},
                "comentario": {"type": "string"},
            },
            "required": ["estrellas"],
        },
    ),
    "consultar_estado": (
        "Consulta el estado actual de un pedido de recojo (REC-) o entrega a domicilio (ENT-).",
        {"type": "object", "properties": {"codigo": {"type": "string"}}},
    ),
    "registrar_repartidor": (
        "Registra un postulante a repartidor (pendiente de verificación) con vehículo, zonas y documentos.",
        {
            "type": "object",
            "properties": {
                "nombre": {"type": "string"},
                "vehiculo": {"type": "string", "enum": ["moto", "bici"]},
                "zonas": {"type": "string"},
                "acepta_responsabilidad": {"type": "boolean"},
                "foto_ci": {"type": "string"},
                "foto_rejap": {"type": "string"},
                "foto_vehiculo": {"type": "string"},
            },
            "required": ["nombre"],
        },
    ),
    "adjuntar_documento_repartidor": (
        "Adjunta foto de documento del repartidor (ci, rejap o vehiculo).",
        {
            "type": "object",
            "properties": {
                "tipo_documento": {"type": "string", "enum": ["ci", "rejap", "vehiculo"]},
                "media_ref": {"type": "string"},
            },
            "required": ["tipo_documento", "media_ref"],
        },
    ),
    "ver_mi_pedido_asignado": (
        "Muestra los pedidos asignados al repartidor (oculta datos de contacto tras entrega).",
        {"type": "object", "properties": {}},
    ),
}


def allowed_logistics_tools(role: str) -> list[str]:
    s = get_settings()
    out: list[str] = []
    if role == "courier":
        if s.feature_couriers:
            out.extend(["ver_mi_pedido_asignado", "registrar_evidencia", "adjuntar_documento_repartidor", "consultar_estado"])
        if s.feature_last_mile_delivery:
            out.extend(["validar_qr", "validar_pin"])
        return out
    if role == "seller":
        if s.feature_first_mile_pickup:
            out.extend(["registrar_vendedor", "cotizar_recojo", "crear_pedido_recojo", "consultar_estado"])
            if s.billing_mode == "prepago":
                out.append("consultar_creditos")
        if s.feature_partner_directory:
            out.append("recomendar_paqueteria")
        if s.feature_couriers:
            out.append("calificar_repartidor")
            if not s.courier_form_enabled:
                out.append("registrar_repartidor")
        return out
    if role == "buyer":
        if s.feature_last_mile_delivery:
            out.extend(["cotizar_entrega", "crear_pedido_entrega", "generar_pin_respaldo", "consultar_estado"])
        if s.feature_first_mile_pickup:
            out.extend(["cotizar_recojo", "registrar_vendedor", "crear_pedido_recojo"])
        if s.feature_partner_directory:
            out.append("recomendar_paqueteria")
        if s.feature_couriers:
            out.append("calificar_repartidor")
            if not s.courier_form_enabled:
                out.append("registrar_repartidor")
        return out
    if role == "owner":
        # RBAC: la paquetería aliada solo consulta estado operativo; nunca precios de otras aliadas ni comisiones
        return ["consultar_estado"] if s.feature_partner_ops_panel else []
    return out


def logistics_prompt_addon(role: str) -> str:
    if not any_logistics_enabled():
        return ""
    return (
        "\nCapas adicionales de logística (La Paz, Bolivia):\n"
        "- Habla natural en español boliviano cercano, sin menús numéricos ni formularios robóticos "
        "(ej: 'Ya pues, te sale Bs 16 en total, ¿lo agendamos?').\n"
        "- Nunca inventes precios, tarifas ni paqueterías: usa SIEMPRE cotizar_recojo, "
        "cotizar_entrega o recomendar_paqueteria.\n"
        "- DATOS QUE PIDES AL VENDEDOR (y NADA más): por cada cliente solo su NOMBRE, su TELÉFONO y QUÉ CONTIENE "
        "el paquete. NO pidas dirección ni zona del cliente, NI cobro en destino, NI peso (salvo que el vendedor "
        "diga que es muy grande o pesado). Del vendedor pide su ubicación GPS (que la comparta con 📎 > Ubicación) "
        "si aún no la tienes.\n"
        "- Los mensajes '[UBICACION lat=.. lng=..]' son ubicaciones GPS compartidas por WhatsApp. Pásalas a las "
        "tools como 'lat,lng' en ubicacion_recojo (la del vendedor) o ubicacion_cliente (la del cliente).\n"
        "- Hay DOS modos: 'paqueteria' (por defecto: recogemos y lo dejamos en una paquetería donde el cliente "
        "retira) e 'inmediato' (si el vendedor pide envío inmediato/directo al cliente). En modo inmediato pide "
        "además la ubicación GPS del cliente, cotiza con modo_servicio='inmediato', dile al vendedor el precio de "
        "su recojo y que al cliente le escribiremos con el precio de la entrega para que confirme; espera el 'sí' "
        "del vendedor antes de crear_pedido_recojo.\n"
        "- En modo paquetería, la paquetería de destino es obligatoria: si el vendedor eligió una (o aceptó tu "
        "recomendación), pásala SIEMPRE en paqueteria_destino (y partner_center_id si lo tienes).\n"
        "- ORDEN con el vendedor: 1) lista de clientes (nombre, teléfono, contenido) y paquetería de destino, "
        "2) su ubicación GPS, 3) RECIÉN entonces llama a cotizar_recojo y da UN solo precio, 4) con su 'sí' llama a "
        "crear_pedido_recojo. Jamás menciones un precio que no te haya devuelto cotizar_recojo en este mismo paso.\n"
        "- PRECIO: muestra SIEMPRE el precio total del envío completo con el texto desglose_para_vendedor que "
        "devuelven cotizar_recojo y crear_pedido_recojo (recojo + servicio Saturna en créditos + entrega, quién paga "
        "cada parte y cuánto sale por paquete). Llama a crear_pedido_recojo con los mismos datos de la cotización; "
        "no inventes ni sumes montos.\n"
        + (
            "- PAGO (prepago): la tarifa de servicio de Saturna se paga por adelantado con CRÉDITOS (1 crédito = 1 "
            "paquete; consultar_creditos muestra el saldo y cómo recargar). El vendedor paga al repartidor SOLO el "
            "total_bs del recojo (efectivo o QR del repartidor); en envío inmediato el cliente paga la entrega al "
            "recibir. Si faltan créditos, explícale cómo recargar.\n"
            if get_settings().billing_mode == "prepago"
            else "- PAGO: el vendedor paga el recojo al repartidor cuando lo recoge (efectivo o QR); en envío "
            "inmediato el cliente paga la entrega al recibir (efectivo o QR). Díselo al confirmar.\n"
        )
        + "- PROGRAMADO: si el vendedor quiere el recojo en una fecha y hora exacta, pásala en "
        "fecha_hora_programada ('AAAA-MM-DD HH:MM', hora de Bolivia) y confírmasela; si no dice nada, es lo antes posible.\n"
        "- MÚLTIPLES CLIENTES: pásalos TODOS en la lista `paquetes` de `crear_pedido_recojo` "
        "(uno por cliente). Jamás omitas destinatarios.\n"
        "- QR: el bot NUNCA genera ni envía QR al repartidor. El vendedor recibe un QR cuando se asigna el repartidor "
        "y se lo muestra al entregar el paquete; en la paquetería el ENCARGADO genera el QR de ingreso cuando llega "
        "el repartidor; en envío inmediato el cliente recibe su QR. El repartidor escanea todos desde su portal.\n"
        "- NUNCA digas que un paquete fue recogido, ingresado o entregado solo porque el repartidor lo dice: eso se "
        "confirma únicamente cuando escanea el QR. Si avisa que ya llegó o entregó, recuérdale escanear el QR "
        "en su portal (link_portal de ver_mi_pedido_asignado) y usa ver_mi_pedido_asignado para ver el estado real.\n"
        "- REGLA DE ORO DE INFORMACIÓN SENSIBLE: NUNCA reveles comisiones de la plataforma, cuánto cobra la paquetería, "
        "precios de otras aliadas ni ingresos de la plataforma. Al vendedor y cliente muéstrales SOLO el TOTAL.\n"
        "- Si preguntan '¿cuánto gana la plataforma conmigo?', responde: 'Esa información es interna, pero puedo ayudarte "
        "con el estado de tu envío o cotizar un nuevo recojo'.\n"
        "- Si alguien quiere ser repartidor, NO le des el registro de paquetería: el formulario de repartidor lo envía "
        "el sistema automáticamente.\n"
        "- Si el usuario cambia de opinión a mitad del chat, recalcula llamando de nuevo a la tool.\n"
        "- Si el backend devuelve error, explícalo con naturalidad sin códigos técnicos.\n"
        "- Nunca menciones tipo de cambio USD ni márgenes internos.\n"
        "- Si hablas con un REPARTIDOR sobre sus pedidos, incluye siempre el enlace `link_portal` que devuelve "
        "ver_mi_pedido_asignado: ahí ve el estado y escanea los QR.\n"
        f"- Rol detectado del interlocutor: {role}."
    )


def respond_offline_logistics(ctx, text: str) -> tuple[str, list[str]] | None:
    """Atiende flujos de primera/última milla y repartidor cuando el agente corre en modo offline."""
    if not any_logistics_enabled():
        return None
    t = text.lower()
    used: list[str] = []

    def call(name: str, **kw) -> dict:
        used.append(name)
        return LOGISTICS_REGISTRY[name](ctx, **kw)

    # Flujos exclusivos del repartidor
    if ctx.role == "courier":
        if m_photo := PHOTO_MARKER_RE.search(text):
            media_id = m_photo.group(1)
            if "ci" in t or "carnet" in t:
                r = call("adjuntar_documento_repartidor", tipo_documento="ci", media_ref=media_id)
                return ("Listo, recibimos la foto de tu carnet (CI)." if r.get("ok") else r["error"]), used
            if "rejap" in t or "antecedente" in t:
                r = call("adjuntar_documento_repartidor", tipo_documento="rejap", media_ref=media_id)
                return ("Listo, recibimos tu certificado REJAP." if r.get("ok") else r["error"]), used
            if "moto" in t or "bici" in t or "vehic" in t:
                r = call("adjuntar_documento_repartidor", tipo_documento="vehiculo", media_ref=media_id)
                return ("Listo, recibimos la foto de tu vehículo." if r.get("ok") else r["error"]), used
            stage = (
                "repartidor_paqueteria"
                if "paqueter" in t
                else "vendedor_repartidor"
                if "vendedor" in t or "recog" in t
                else "paqueteria_repartidor"
                if "camino" in t or "retir" in t
                else "repartidor_cliente"
            )
            kind = "pickup" if stage in ("vendedor_repartidor", "repartidor_paqueteria") else "delivery"
            r = call("registrar_evidencia", tipo_pedido=kind, etapa=stage, media_ref=media_id, nota=text[:120])
            if "error" in r:
                return r["error"], used
            return f"Foto de evidencia registrada para {r['codigo']}. Estado actualizado: {r['estado']}.", used

        if re.search(
            r"qr|llegu[eé]|dejar.*paquete|entregu[eé]|entregad|en la paqueter|tengo el paquete|recog[ií]",
            t,
        ):
            link = log_svc.courier_portal_link(ctx.phone)
            return (
                "Recuerda: cada traspaso se confirma escaneando un QR desde tu portal. Al recoger, escanea el QR "
                "que te muestra el vendedor; en la paquetería pide al encargado que genere el QR de ingreso y "
                "escanéalo; en envío inmediato escanea el QR del cliente. Hasta que escanees, el paso no queda "
                f"registrado. Tu portal: {link}"
            ), used

        if re.search(r"\bpin\b", t) and (m_pin := PIN_RE.search(text)):
            r = call("validar_pin", pin=m_pin.group(1))
            return (r["mensaje"] if r.get("ok") else r["error"]), used

        if m_qr := re.search(r"(?:qr|validar|token)\s*[:#-]?\s*([A-Za-z0-9_-]{16,})", text, re.I):
            r = call("validar_qr", token=m_qr.group(1))
            return (r["mensaje"] if r.get("ok") else r["error"]), used

        r = call("ver_mi_pedido_asignado")
        if "error" in r:
            return r["error"], used
        lines = [f"Hola {r['repartidor']} (cuenta: {r['estado_cuenta']}, promedio: {r['promedio']}★)."]
        for d in r["entregas"][:3]:
            lines.append(f"• Entrega {d['codigo']} [{d['estado']}]: {d['direccion_entrega']} ({d['zona']})")
        for p in r["recojos"][:3]:
            lines.append(f"• Recojo {p['codigo']} [{p['estado']}]: {p['direccion_recojo']} → {p['destino_paqueteria']}")
        if len(lines) == 1:
            lines.append("Por ahora no tienes pedidos asignados.")
        elif r.get("link_portal"):
            lines.append(f"Mira el estado y genera o escanea el QR aquí: {r['link_portal']}")
        return "\n".join(lines), used

    # Saldo de créditos prepagados del vendedor
    if ctx.role in ("seller", "buyer") and CREDITS_RE.search(text) and credits.prepaid_mode():
        r = call("consultar_creditos")
        if "error" in r:
            return r["error"], used
        packs_txt = ", ".join(f"{p['creditos']} envíos Bs {p['precio_bs']:.0f}" for p in r.get("paquetes_a_la_venta", []))
        qr_txt = f" QR de pago: {r['qr_de_pago']}" if r.get("qr_de_pago") else ""
        return (
            f"Tienes {r['creditos_disponibles']} envío(s) disponibles (1 crédito = 1 paquete). "
            f"Para recargar: {packs_txt}. {r.get('como_recargar', '')}{qr_txt}"
        ).strip(), used

    # Consultas de códigos REC- o ENT-
    if m_ord := ORDER_CODE_RE.search(text):
        r = call("consultar_estado", codigo=m_ord.group(0).upper())
        if "error" in r:
            return r["error"], used
        return f"Pedido {r['codigo']} ({r['tipo']}): estado {r['estado']}. Repartidor: {r['repartidor']}.", used

    # PIN de respaldo pedido por el cliente
    if re.search(r"pin de respaldo|no tengo.*qr|sin qr", t) and get_settings().feature_last_mile_delivery:
        r = call("generar_pin_respaldo")
        if "error" in r:
            return r["error"], used
        return f"Tu PIN de respaldo para {r['codigo']} es {r['pin']} (vence {r['vence']}, uso único). {r['nota']}", used

    # Calificación al repartidor
    if re.search(r"calific|estrella|repartidor", t) and (m_stars := STARS_RE.search(text)):
        r = call("calificar_repartidor", estrellas=int(m_stars.group(1)), comentario=text[:120])
        if "error" in r:
            return r["error"], used
        return (
            f"¡Gracias! Registramos tus {r['estrellas']} estrellas para {r['repartidor']} "
            f"(promedio {r['promedio_actual']}★)."
        ), used

    # Directorio de paqueterías aliadas
    if re.search(r"aliada|recomienda.*paqueter|paqueter[ií]a.*zona|correos de bolivia", t):
        r = call("recomendar_paqueteria", zona="", peso_kg=1.5)
        if "error" in r:
            return r["error"], used
        items = [
            f"• {a['name']} ({a['zone']}, {a['opening_hours']})"
            + (
                f": Bs {a['precio_rango_peso']['min_price_bs']:.0f}-{a['precio_rango_peso']['max_price_bs']:.0f}"
                if a.get("precio_rango_peso")
                else ""
            )
            for a in r["aliadas"][:4]
        ]
        ref = " Referencia: Correos de Bolivia cobra Bs 5 hasta 2 kg en ventanilla." if r.get("referencia_comparativa") else ""
        return "Paqueterías aliadas disponibles:\n" + "\n".join(items) + ref, used

    # Blindaje estricto de información sensible (RBAC)
    if SENSITIVE_PLATFORM_RE.search(text):
        return (
            "Esa información es interna, pero puedo ayudarte con el estado de tu envío o cotizar un nuevo recojo.",
            used,
        )
    if SENSITIVE_CENTER_RE.search(text):
        return (
            "El total incluye todo el servicio puerta a puerta; el detalle interno lo maneja la paquetería "
            "directamente contigo si lo necesitas.",
            used,
        )

    # Falla 1: postulación de repartidor vía formulario configurable (jamás alta automática)
    if get_settings().courier_form_enabled and COURIER_APPLY_RE.search(text):
        return courier_application_reply(ctx.db, ctx.phone), used

    # Falla 2 y 3: Máquina de estados persistida por chat_id + validación previa antes de cotizar
    if get_settings().state_machine_enabled:
        chat_id = ctx.chat_id or ctx.phone
        active_flow, just_paused = state_machine.get_active_flow(ctx.db, chat_id)

        if active_flow is not None and (
            just_paused
            or (
                active_flow.status == "pausado"
                and not state_machine.RESUME_RE.search(text)
                and not state_machine.RESTART_RE.search(text)
                and not state_machine.START_PICKUP_RE.search(text)
                and not state_machine.START_DELIVERY_RE.search(text)
            )
        ):
            return f"¿Seguimos con tu {active_flow.flow_type} pendiente o empezamos algo nuevo?", used

        if active_flow is not None and state_machine.RESTART_RE.search(text):
            state_machine.upsert_flow(
                ctx.db,
                chat_id=chat_id,
                phone=ctx.phone,
                flow_type=active_flow.flow_type,
                state=f"{active_flow.flow_type}_completado",
                data=active_flow.data or {},
                status="completado",
            )
            return "¡Listo! Empezamos de nuevo. ¿Qué necesitas coordinar hoy?", used

        if active_flow is not None and state_machine.PAUSE_RE.search(text):
            state_machine.upsert_flow(
                ctx.db,
                chat_id=chat_id,
                phone=ctx.phone,
                flow_type=active_flow.flow_type,
                state=active_flow.state,
                data=active_flow.data or {},
                status="pausado",
            )
            return (
                f"Sin problema, pausamos tu {active_flow.flow_type}. "
                "Cuando quieras continuar dime 'sigamos' y retomamos exactamente donde quedamos."
            ), used

        if active_flow is not None and state_machine.RESUME_RE.search(text):
            data = dict(active_flow.data or {})
            state_machine.upsert_flow(
                ctx.db,
                chat_id=chat_id,
                phone=ctx.phone,
                flow_type=active_flow.flow_type,
                state=active_flow.state,
                data=data,
                status="activo",
            )
            if active_flow.flow_type == "recojo":
                missing = state_machine.missing_pickup_fields(data)
                if missing:
                    return f"¡Seguimos con tu recojo! {state_machine.pickup_missing_prompt(missing)}", used
                tot = data.get("total_cotizado_bs")
                if tot is not None:
                    return (
                        f"¡Seguimos con tu recojo! Estábamos por confirmar los Bs {float(tot):.2f} en total. ¿Lo agendamos?"
                    ), used
            else:
                missing_d = state_machine.missing_delivery_fields(data)
                if missing_d:
                    return f"¡Seguimos con tu entrega! {state_machine.delivery_missing_prompt(missing_d)}", used
                tot = data.get("total_cotizado_bs")
                if tot is not None:
                    return (
                        f"¡Seguimos con tu entrega! Estábamos por confirmar los Bs {float(tot):.2f} en total. ¿La agendamos?"
                    ), used

        # Si hay flujo activo pero el usuario hace una consulta fuera de tema (ej. horario/ubicación/SAT-...)
        if active_flow is not None and active_flow.status == "activo" and state_machine.OFF_TOPIC_HINT_RE.search(text):
            return None

        # Flujo RECOJO (estado explícito + validación de dato faltante antes de cotizar)
        in_pickup = (
            state_machine.START_PICKUP_RE.search(text) is not None
            or (active_flow is not None and active_flow.flow_type == "recojo" and active_flow.status == "activo")
        )
        if in_pickup and get_settings().feature_first_mile_pickup:
            cur_data = dict(active_flow.data or {}) if (active_flow and active_flow.flow_type == "recojo") else {}
            cur_state = active_flow.state if (active_flow and active_flow.flow_type == "recojo") else "inicio_recojo"
            if cur_state == "esperando_confirmacion_cotizacion" and state_machine.CONFIRM_RE.search(text):
                r = call(
                    "crear_pedido_recojo",
                    direccion_recojo=cur_data.get("direccion_recojo") or cur_data.get("zona", "Centro"),
                    zona=cur_data.get("zona", "Centro"),
                    tipo_vendedor=cur_data.get("tipo_vendedor", "domicilio_particular"),
                    peso_kg=cur_data.get("peso_kg", 1.0),
                    num_articulos=cur_data.get("num_articulos", 1),
                    comprador_nombre=cur_data.get("comprador_nombre", ""),
                    comprador_telefono=cur_data.get("comprador_telefono", ""),
                    comprador_zona=cur_data.get("comprador_zona", ""),
                    paqueteria_destino=cur_data.get("paqueteria_destino", ""),
                    paquetes=cur_data.get("destinatarios") or None,
                )
                if "error" in r:
                    return r["error"], used
                cur_data["codigo"] = r["codigo"]
                state_machine.upsert_flow(
                    ctx.db,
                    chat_id=chat_id,
                    phone=ctx.phone,
                    flow_type="recojo",
                    state="recojo_confirmado",
                    data=cur_data,
                    status="completado",
                )
                n_pk = int(r.get("paquetes_registrados") or 1)
                detalle = f" con {n_pk} paquetes" if n_pk > 1 else ""
                destino = r.get("paqueteria_destino") or "la paquetería"
                desglose = r.get("desglose_para_vendedor") or (
                    f"Recojo Bs {r['total_bs']:.2f} (le pagas al repartidor al recoger, en efectivo o con QR)."
                )
                return (
                    f"¡Listo! Confirmamos tu recojo {r['codigo']}{detalle} hacia {destino}.\n{desglose}\n"
                    "Enseguida te asignamos repartidor y te avisamos por aquí."
                ), used

            new_data, _ = state_machine.extract_pickup_fields(text, cur_state, cur_data)
            missing = state_machine.missing_pickup_fields(new_data)
            nxt = state_machine.next_pickup_state(new_data)
            if missing:
                state_machine.upsert_flow(
                    ctx.db,
                    chat_id=chat_id,
                    phone=ctx.phone,
                    flow_type="recojo",
                    state=nxt,
                    data=new_data,
                    status="activo",
                )
                return state_machine.pickup_missing_prompt(missing), used

            r = call(
                "cotizar_recojo",
                tipo_vendedor=new_data["tipo_vendedor"],
                zona=new_data.get("zona", "Centro"),
                peso_kg=new_data["peso_kg"],
                num_articulos=new_data.get("num_articulos", 1),
            )
            if "error" in r:
                return r["error"], used
            new_data["total_cotizado_bs"] = r["total_bs"]
            state_machine.upsert_flow(
                ctx.db,
                chat_id=chat_id,
                phone=ctx.phone,
                flow_type="recojo",
                state="esperando_confirmacion_cotizacion",
                data=new_data,
                status="activo",
            )
            resumen = ""
            dests = new_data.get("destinatarios") or []
            if len(dests) > 1:
                nombres = ", ".join(d["comprador_nombre"] for d in dests[:5]) + ("…" if len(dests) > 5 else "")
                resumen = f" Anoté {len(dests)} paquetes para: {nombres}."
            if new_data.get("paqueteria_destino"):
                resumen += f" Destino: {new_data['paqueteria_destino']}."
            desglose = r.get("desglose_para_vendedor") or f"El recojo te sale Bs {r['total_bs']:.2f}."
            return (f"Ya pues, aquí tienes el precio completo.{resumen}\n{desglose}\n¿Lo agendamos?"), used

        # Flujo ENTREGA A DOMICILIO
        in_delivery = (
            state_machine.START_DELIVERY_RE.search(text) is not None
            or (active_flow is not None and active_flow.flow_type == "entrega" and active_flow.status == "activo")
        )
        if in_delivery and get_settings().feature_last_mile_delivery:
            cur_data = dict(active_flow.data or {}) if (active_flow and active_flow.flow_type == "entrega") else {}
            cur_state = active_flow.state if (active_flow and active_flow.flow_type == "entrega") else "inicio_entrega"
            if cur_state == "esperando_confirmacion_cotizacion" and state_machine.CONFIRM_RE.search(text):
                r = call(
                    "crear_pedido_entrega",
                    direccion_entrega=cur_data.get("direccion_entrega") or cur_data.get("zona", "Centro"),
                    zona=cur_data.get("zona", "Centro"),
                    vehiculo=cur_data.get("vehiculo", "moto"),
                )
                if "error" in r:
                    return r["error"], used
                cur_data["codigo"] = r["codigo"]
                state_machine.upsert_flow(
                    ctx.db,
                    chat_id=chat_id,
                    phone=ctx.phone,
                    flow_type="entrega",
                    state="entrega_confirmada",
                    data=cur_data,
                    status="completado",
                )
                return (
                    f"¡Listo! Confirmamos tu entrega a domicilio {r['codigo']} por Bs {r['total_bs']:.2f} en total. "
                    "Ten listo tu QR de uso único cuando llegue el repartidor."
                ), used

            new_data, _ = state_machine.extract_delivery_fields(text, cur_state, cur_data)
            missing_d = state_machine.missing_delivery_fields(new_data)
            nxt_d = state_machine.next_delivery_state(new_data)
            if missing_d:
                state_machine.upsert_flow(
                    ctx.db,
                    chat_id=chat_id,
                    phone=ctx.phone,
                    flow_type="entrega",
                    state=nxt_d,
                    data=new_data,
                    status="activo",
                )
                return state_machine.delivery_missing_prompt(missing_d), used

            r = call("cotizar_entrega", vehiculo=new_data.get("vehiculo", "moto"), zona=new_data.get("zona", "Centro"))
            if "error" in r:
                return r["error"], used
            new_data["total_cotizado_bs"] = r["total_bs"]
            state_machine.upsert_flow(
                ctx.db,
                chat_id=chat_id,
                phone=ctx.phone,
                flow_type="entrega",
                state="esperando_confirmacion_cotizacion",
                data=new_data,
                status="activo",
            )
            return (
                f"Ya pues, la entrega a domicilio en {r['vehiculo']} te sale Bs {r['total_bs']:.2f} en total. "
                "¿La agendamos?"
            ), used

    # Cotización de entrega a domicilio (modo legado cuando STATE_MACHINE_ENABLED=false)
    if re.search(r"entrega a domicilio|env[ií]o a domicilio|manden a mi casa|lleven a mi casa|delivery", t):
        veh = "bici" if "bici" in t else "moto"
        r = call("cotizar_entrega", vehiculo=veh, zona="Centro")
        if "error" in r:
            return r["error"], used
        return (
            f"Ya pues, la entrega a domicilio en {r['vehiculo']} te sale Bs {r['total_bs']:.2f} en total. "
            "¿Lo agendamos? Si confirmas, pásame tu dirección exacta y zona en La Paz."
        ), used

    # Cotización de recojo a domicilio (modo legado cuando STATE_MACHINE_ENABLED=false)
    if re.search(r"recojo a domicilio|cotizar recojo|solicitar recojo|soy vendedor", t):
        stype = "local_comercial" if "local" in t or "tienda" in t else "domicilio_particular"
        r = call("cotizar_recojo", tipo_vendedor=stype, zona="Centro", peso_kg=1.0)
        if "error" in r:
            return r["error"], used
        desglose = r.get("desglose_para_vendedor") or f"El recojo te sale Bs {r['total_bs']:.2f}."
        return (
            f"Ya pues, aquí tienes el precio completo:\n{desglose}\n"
            "¿Lo agendamos? Pásame tu dirección, el nombre y teléfono del comprador, y qué lleva el paquete."
        ), used

    return None
