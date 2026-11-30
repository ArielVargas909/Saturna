"""Herramientas conversacionales aditivas para primera milla (recojo), última milla (entrega),
repartidores, validación QR/PIN y directorio curado de paqueterías aliadas.

Todas las herramientas están protegidas por feature flags y verifican el rol/teléfono
desde el objeto Ctx del servidor (nunca confían en datos no autorizados del prompt).
"""
import re
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import get_settings
from app.modules.logistics import partners as partners_svc
from app.modules.logistics import pricing, qr_delivery
from app.modules.logistics import service as log_svc
from app.modules.logistics.models import Courier, Delivery, DeliveryRequest, Pickup, PickupRequest

LOGISTICS_INTENT_RE = re.compile(
    r"(recojo a domicilio|solicitar recojo|cotizar recojo|soy vendedor|registrarme como vendedor|"
    r"quiero ser repartidor|soy repartidor|registrarme como repartidor|"
    r"entrega a domicilio|env[ií]o a domicilio|manden a mi casa|lleven a mi casa|delivery|"
    r"paqueter[ií]a aliada|recomienda.*paqueter|correos de bolivia|"
    r"\bREC-[A-Z0-9]{6}\b|\bENT-[A-Z0-9]{6}\b|pin de respaldo|calificar repartidor)",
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


def cotizar_recojo(
    ctx,
    tipo_vendedor: str = "domicilio_particular",
    zona: str = "Centro",
    km_adicionales: float = 0.0,
    peso_kg: float = 1.0,
    voluminoso: bool = False,
    num_articulos: int = 1,
    ventana_restringida: bool = False,
    tarifa_paqueteria_bs: float = 0.0,
    entrega_opcional_bs: float = 0.0,
) -> dict:
    if not get_settings().feature_first_mile_pickup:
        return {"error": "El servicio de recojo a domicilio no está habilitado por ahora."}
    q = pricing.quote_pickup(
        seller_type=tipo_vendedor,
        zone=zona,
        extra_km=_to_float(km_adicionales, 0.0),
        weight_kg=_to_float(peso_kg, 1.0),
        oversized=_to_bool(voluminoso, False),
        num_items=_to_int(num_articulos, 1),
        restricted_window=_to_bool(ventana_restringida, False),
        center_fee_bs=_to_dec(tarifa_paqueteria_bs),
        optional_delivery_fee_bs=_to_dec(entrega_opcional_bs),
    )
    return {k: v for k, v in q.items() if k != "_decimals"}


def cotizar_entrega(
    ctx,
    vehiculo: str = "moto",
    zona: str = "Centro",
    km_adicionales: float = 0.0,
    nocturno: str = "",
    tarifa_paqueteria_bs: float = 0.0,
) -> dict:
    if not get_settings().feature_last_mile_delivery:
        return {"error": "El servicio de entrega a domicilio no está habilitado por ahora."}
    is_night = None if str(nocturno).strip() == "" else _to_bool(nocturno)
    q = pricing.quote_delivery(
        vehicle_type=vehiculo,
        zone=zona,
        extra_km=_to_float(km_adicionales, 0.0),
        is_night=is_night,
        center_fee_bs=_to_dec(tarifa_paqueteria_bs),
    )
    return {k: v for k, v in q.items() if k != "_decimals"}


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
    tarifa_paqueteria_bs: float = 0.0,
) -> dict:
    if not get_settings().feature_first_mile_pickup:
        return {"error": "El servicio de recojo a domicilio no está habilitado por ahora."}
    if not (direccion_recojo or "").strip():
        return {"error": "Indícame tu dirección exacta en La Paz para coordinar el recojo."}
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
            num_items=_to_int(num_articulos, 1),
            restricted_window=_to_bool(ventana_restringida, False),
            time_window=horario,
            partner_center_id=pid,
            destination_center_name=paqueteria_destino,
            package_description=descripcion,
            center_fee_bs=_to_dec(tarifa_paqueteria_bs),
            tenant_id=ctx.tenant_id or ctx.tenant_scope,
        )
    except HTTPException as exc:
        return {"error": str(exc.detail)}
    return {
        "ok": True,
        "pickup_id": pickup.id,
        "codigo": req.code,
        "estado": pickup.status,
        "paqueteria_destino": req.destination_center_name,
        "desglose_bs": quote["desglose_bs"],
        "nota": "Pedido confirmado. Enseguida asignamos un repartidor verificado y te avisamos por acá.",
    }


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
        "desglose_bs": quote["desglose_bs"],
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
    return qr_delivery.validate_qr_for_delivery(ctx.db, delivery_id=did, courier_phone=ctx.phone, token=token)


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
    return qr_delivery.validate_pin_for_delivery(ctx.db, delivery_id=did, courier_phone=ctx.phone, pin=pin)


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
    )
}

LOGISTICS_SCHEMAS = {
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
                "tarifa_paqueteria_bs": {"type": "number"},
                "entrega_opcional_bs": {"type": "number"},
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
        "Confirma un pedido de recojo a domicilio del vendedor tras mostrarle el desglose completo.",
        {
            "type": "object",
            "properties": {
                "nombre_vendedor": {"type": "string"},
                "direccion_recojo": {"type": "string"},
                "zona": {"type": "string"},
                "tipo_vendedor": {"type": "string", "enum": ["local_comercial", "domicilio_particular"]},
                "km_adicionales": {"type": "number"},
                "peso_kg": {"type": "number"},
                "voluminoso": {"type": "boolean"},
                "num_articulos": {"type": "integer"},
                "ventana_restringida": {"type": "boolean"},
                "horario": {"type": "string"},
                "paqueteria_destino": {"type": "string"},
                "partner_center_id": {"type": "integer"},
                "descripcion": {"type": "string"},
                "tarifa_paqueteria_bs": {"type": "number"},
            },
            "required": ["direccion_recojo"],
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
        if s.feature_partner_directory:
            out.append("recomendar_paqueteria")
        if s.feature_couriers:
            out.extend(["calificar_repartidor", "registrar_repartidor"])
        return out
    if role == "buyer":
        if s.feature_last_mile_delivery:
            out.extend(["cotizar_entrega", "crear_pedido_entrega", "generar_pin_respaldo", "consultar_estado"])
        if s.feature_first_mile_pickup:
            out.extend(["cotizar_recojo", "registrar_vendedor", "crear_pedido_recojo"])
        if s.feature_partner_directory:
            out.append("recomendar_paqueteria")
        if s.feature_couriers:
            out.extend(["calificar_repartidor", "registrar_repartidor"])
        return out
    if role == "owner":
        if s.feature_logistics_admin:
            out.extend(["asignar_repartidor", "consultar_estado"])
        if s.feature_partner_directory:
            out.append("recomendar_paqueteria")
        return out
    return out


def logistics_prompt_addon(role: str) -> str:
    if not any_logistics_enabled():
        return ""
    return (
        "\nCapas adicionales de logística (La Paz, Bolivia):\n"
        "- Habla natural en español boliviano, sin menús numéricos rígidos ni formularios robóticos.\n"
        "- Nunca inventes precios, tarifas ni paqueterías: usa SIEMPRE cotizar_recojo, cotizar_entrega o recomendar_paqueteria.\n"
        "- Muestra el desglose completo (recojo/entrega + paquetería + comisión Bs 3) ANTES de confirmar un pedido.\n"
        "- Si el usuario cambia de opinión en medio del chat (zona, vehículo, peso, cantidad), vuelve a cotizar.\n"
        "- Si una herramienta devuelve un error, explícalo con claridad y calidez sin códigos técnicos.\n"
        "- Nunca menciones tipo de cambio USD ni márgenes internos.\n"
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
        return "\n".join(lines), used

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

    # Cotización de entrega a domicilio
    if re.search(r"entrega a domicilio|env[ií]o a domicilio|manden a mi casa|lleven a mi casa|delivery", t):
        veh = "bici" if "bici" in t else "moto"
        r = call("cotizar_entrega", vehiculo=veh, zona="Centro")
        if "error" in r:
            return r["error"], used
        d = r["desglose_bs"]
        return (
            f"Te cotizo la entrega a domicilio en {r['vehiculo']}: base Bs {d['tarifa_base_entrega']:.2f}, "
            f"distancia Bs {d['recargo_distancia']:.2f}, nocturno Bs {d['recargo_nocturno']:.2f}, "
            f"comisión plataforma Bs {d['comision_plataforma']:.2f}. Total estimado: Bs {d['total']:.2f}. "
            "Si confirmas, pásame tu dirección exacta y zona en La Paz."
        ), used

    # Cotización de recojo a domicilio (vendedor)
    if re.search(r"recojo a domicilio|cotizar recojo|solicitar recojo|soy vendedor", t):
        stype = "local_comercial" if "local" in t or "tienda" in t else "domicilio_particular"
        r = call("cotizar_recojo", tipo_vendedor=stype, zona="Centro")
        if "error" in r:
            return r["error"], used
        d = r["desglose_bs"]
        return (
            f"Te cotizo el recojo ({r['tipo_vendedor'].replace('_', ' ')}): base Bs {d['tarifa_base_recojo']:.2f}, "
            f"comisión plataforma Bs {d['comision_plataforma']:.2f}. Total recojo: Bs {d['total']:.2f} "
            "(más tarifa de la paquetería que elijas). ¿Desde qué dirección y zona recogemos?"
        ), used

    return None
