"""Cotizadores deterministas de primera milla (recojo) y última milla (entrega) para La Paz, Bolivia.

Todas las tarifas están en bolivianos (Bs). El tipo de cambio interno (INTERNAL_USD_BOB_RATE)
jamás se expone al usuario final.
"""
import math
import unicodedata
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from app.core.timeutil import to_local, utcnow

CONSOLIDATED_URBAN_ZONES = (
    "Centro",
    "Miraflores",
    "Sopocachi",
    "San Pedro",
    "San Jorge",
)
_CONSOLIDATED_NORM = {"centro", "miraflores", "sopocachi", "san pedro", "san jorge"}

# Tarifas de recojo (primera milla)
PICKUP_BASE_LOCAL_BS = Decimal("8.00")
PICKUP_BASE_HOME_BS = Decimal("12.00")
PICKUP_DISTANCE_PER_KM_BS = Decimal("1.50")
PICKUP_HEAVY_OR_BULKY_BS = Decimal("3.00")
PICKUP_EXTRA_ITEM_BS = Decimal("1.00")
PICKUP_RESTRICTED_WINDOW_BS = Decimal("3.00")

# Tarifas de entrega a domicilio (última milla)
DELIVERY_BASE_MOTO_BS = Decimal("12.00")
DELIVERY_BASE_BIKE_BS = Decimal("10.00")
DELIVERY_DISTANCE_PER_KM_BS = Decimal("2.00")
DELIVERY_NIGHT_SURCHARGE_BS = Decimal("4.00")

# Comisiones de plataforma: se configuran SOLO en .env (COMMISSION_PICKUP_BS / COMMISSION_DELIVERY_BS) y dependen
# del modo de cobro (BILLING_MODE). Antes había constantes duplicadas aquí que podían desincronizarse.

# Topes de cordura: evitan cotizaciones absurdas si un dato se interpreta mal (p. ej. un teléfono como cantidad)
MAX_ITEMS_PER_PICKUP = 50
MAX_EXTRA_KM = 40.0
MAX_WEIGHT_KG = 150.0


def prepaid_mode() -> bool:
    from app.core.config import get_settings

    return get_settings().billing_mode == "prepago"


def commission_pickup_bs() -> Decimal:
    """Comisión de Saturna que va DENTRO del total que el repartidor cobra al vendedor.

    En modo prepago es 0: el vendedor ya pagó a Saturna con créditos y el repartidor cobra solo su tarifa.
    """
    from app.core.config import get_settings

    if prepaid_mode():
        return Decimal("0.00")
    return _q(Decimal(str(get_settings().commission_pickup_bs)))


def commission_delivery_bs() -> Decimal:
    """Comisión de Saturna por entrega a domicilio desde la paquetería (se registra siempre).

    En modo comisión va dentro del total que paga el cliente; en prepago se factura a la paquetería
    (ver `delivery_commission_in_total`), así el repartidor no maneja dinero de Saturna.
    """
    from app.core.config import get_settings

    return _q(Decimal(str(get_settings().commission_delivery_bs)))


def delivery_commission_in_total() -> bool:
    return not prepaid_mode()


def immediate_delivery_commission_bs() -> Decimal:
    """Comisión que el repartidor cobra al cliente en un envío inmediato (0 en prepago: ya se pagó con créditos)."""
    return Decimal("0.00") if prepaid_mode() else commission_delivery_bs()


def check_pickup_limits(*, num_items: int = 1, extra_km: float = 0.0, weight_kg: float = 1.0) -> str | None:
    """Devuelve un mensaje amable si algún dato está fuera de rango (o None si todo es razonable)."""
    if int(num_items or 1) > MAX_ITEMS_PER_PICKUP:
        return (
            f"Para más de {MAX_ITEMS_PER_PICKUP} paquetes en un solo recojo coordinamos un envío especial. "
            "¿Me confirmas cuántos paquetes son en realidad?"
        )
    if float(extra_km or 0) > MAX_EXTRA_KM:
        return "Esa distancia está fuera de nuestra zona de cobertura en La Paz y El Alto. ¿Me confirmas la dirección?"
    if float(weight_kg or 0) > MAX_WEIGHT_KG:
        return "Ese peso es muy alto para un recojo en moto. ¿Me confirmas cuántos kilos pesa en total?"
    return None


def _q(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _norm_zone(zone: str) -> str:
    raw = unicodedata.normalize("NFD", (zone or "").strip().lower())
    clean = "".join(ch for ch in raw if unicodedata.category(ch) != "Mn")
    return " ".join(clean.split())


def is_consolidated_zone(zone: str) -> bool:
    norm = _norm_zone(zone)
    if not norm:
        return True
    return any(z in norm for z in _CONSOLIDATED_NORM)


def is_night_bolivia(now_utc: datetime | None = None) -> bool:
    """Recargo nocturno en La Paz después de las 20:00 (y antes de las 06:00)."""
    local_hour = to_local(now_utc or utcnow()).hour
    return local_hour >= 20 or local_hour < 6


def quote_pickup(
    *,
    seller_type: str = "domicilio_particular",
    zone: str = "Centro",
    extra_km: float = 0.0,
    weight_kg: float = 1.0,
    oversized: bool = False,
    num_items: int = 1,
    restricted_window: bool = False,
    center_fee_bs: Decimal = Decimal("0.00"),
    optional_delivery_fee_bs: Decimal = Decimal("0.00"),
) -> dict:
    """Calcula el desglose completo de un recojo a domicilio del vendedor."""
    stype = "local_comercial" if seller_type == "local_comercial" else "domicilio_particular"
    base_bs = PICKUP_BASE_LOCAL_BS if stype == "local_comercial" else PICKUP_BASE_HOME_BS

    consolidated = is_consolidated_zone(zone)
    km = max(0.0, float(extra_km or 0.0))
    distance_bs = Decimal("0.00") if consolidated else _q(Decimal(str(round(km, 2))) * PICKUP_DISTANCE_PER_KM_BS)

    weight = max(0.0, float(weight_kg or 0.0))
    weight_volume_bs = PICKUP_HEAVY_OR_BULKY_BS if (weight > 5.0 or bool(oversized)) else Decimal("0.00")

    items = max(1, int(num_items or 1))
    batch_bs = _q(Decimal(items - 1) * PICKUP_EXTRA_ITEM_BS)

    window_bs = PICKUP_RESTRICTED_WINDOW_BS if restricted_window else Decimal("0.00")

    courier_fee_bs = _q(base_bs + distance_bs + weight_volume_bs + batch_bs + window_bs)
    center_bs = _q(Decimal(str(center_fee_bs or 0)))
    opt_delivery_bs = _q(Decimal(str(optional_delivery_fee_bs or 0)))
    commission_bs = commission_pickup_bs()
    total_bs = _q(courier_fee_bs + center_bs + opt_delivery_bs + commission_bs)

    return {
        "tipo_vendedor": stype,
        "zona": zone or "Centro",
        "en_radio_urbano_consolidado": consolidated,
        "km_adicionales": 0.0 if consolidated else round(km, 2),
        "peso_kg": round(weight, 2),
        "voluminoso": bool(oversized),
        "cantidad_articulos": items,
        "ventana_horaria_restringida": bool(restricted_window),
        "desglose_bs": {
            "tarifa_base_recojo": float(base_bs),
            "recargo_distancia": float(distance_bs),
            "recargo_peso_volumen": float(weight_volume_bs),
            "recargo_lote": float(batch_bs),
            "recargo_ventana_horaria": float(window_bs),
            "subtotal_recojo_repartidor": float(courier_fee_bs),
            "tarifa_paqueteria": float(center_bs),
            "entrega_opcional": float(opt_delivery_bs),
            "comision_plataforma": float(commission_bs),
            "total": float(total_bs),
        },
        "_decimals": {
            "base_fee_bs": base_bs,
            "distance_fee_bs": distance_bs,
            "weight_volume_fee_bs": weight_volume_bs,
            "batch_fee_bs": batch_bs,
            "window_fee_bs": window_bs,
            "courier_fee_bs": courier_fee_bs,
            "center_fee_bs": center_bs,
            "optional_delivery_fee_bs": opt_delivery_bs,
            "platform_commission_bs": commission_bs,
            "total_bs": total_bs,
        },
    }


def quote_delivery(
    *,
    vehicle_type: str = "moto",
    zone: str = "Centro",
    extra_km: float = 0.0,
    is_night: bool | None = None,
    center_fee_bs: Decimal = Decimal("0.00"),
    now_utc: datetime | None = None,
) -> dict:
    """Calcula el desglose completo de una entrega a domicilio (última milla)."""
    vtype = "bici" if (vehicle_type or "").strip().lower() in ("bici", "bicicleta") else "moto"
    base_bs = DELIVERY_BASE_BIKE_BS if vtype == "bici" else DELIVERY_BASE_MOTO_BS

    consolidated = is_consolidated_zone(zone)
    km = max(0.0, float(extra_km or 0.0))
    distance_bs = _q(Decimal(str(round(km, 2))) * DELIVERY_DISTANCE_PER_KM_BS)

    night_applied = is_night_bolivia(now_utc) if is_night is None else bool(is_night)
    night_bs = DELIVERY_NIGHT_SURCHARGE_BS if night_applied else Decimal("0.00")

    courier_fee_bs = _q(base_bs + distance_bs + night_bs)
    center_bs = _q(Decimal(str(center_fee_bs or 0)))
    commission_bs = commission_delivery_bs()
    in_total = delivery_commission_in_total()
    total_bs = _q(courier_fee_bs + center_bs + (commission_bs if in_total else Decimal("0.00")))

    return {
        "vehiculo": vtype,
        "zona": zone or "Centro",
        "en_radio_urbano_consolidado": consolidated,
        "km_adicionales": round(km, 2),
        "horario_nocturno": night_applied,
        "desglose_bs": {
            "tarifa_base_entrega": float(base_bs),
            "recargo_distancia": float(distance_bs),
            "recargo_nocturno": float(night_bs),
            "subtotal_entrega_repartidor": float(courier_fee_bs),
            "tarifa_paqueteria": float(center_bs),
            "comision_plataforma": float(commission_bs) if in_total else 0.0,
            "total": float(total_bs),
        },
        "_decimals": {
            "base_fee_bs": base_bs,
            "distance_fee_bs": distance_bs,
            "night_fee_bs": night_bs,
            "courier_fee_bs": courier_fee_bs,
            "center_fee_bs": center_bs,
            "platform_commission_bs": commission_bs,
            "total_bs": total_bs,
        },
    }


# Envío inmediato (vendedor → cliente sin pasar por paquetería): precio por distancia GPS
IMMEDIATE_INCLUDED_KM = 3.0
ROAD_FACTOR = 1.3  # la distancia por calle en La Paz es ~30% mayor que en línea recta


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def quote_immediate_delivery(
    pickup_lat: float | None,
    pickup_lng: float | None,
    dest_lat: float | None,
    dest_lng: float | None,
    *,
    vehicle_type: str = "moto",
    now_utc: datetime | None = None,
) -> dict:
    """Precio de entrega que paga el cliente en el envío inmediato, calculado con las dos ubicaciones GPS."""
    road_km = 0.0
    if None not in (pickup_lat, pickup_lng, dest_lat, dest_lng):
        road_km = round(haversine_km(pickup_lat, pickup_lng, dest_lat, dest_lng) * ROAD_FACTOR, 1)
    extra_km = max(0.0, road_km - IMMEDIATE_INCLUDED_KM)
    q = quote_delivery(vehicle_type=vehicle_type, zone="", extra_km=extra_km, now_utc=now_utc)
    return {
        "distancia_km": road_km,
        "km_cobrados": round(extra_km, 1),
        "total_bs": q["desglose_bs"]["total"],
        "subtotal_repartidor_bs": q["desglose_bs"]["subtotal_entrega_repartidor"],
        "horario_nocturno": q["horario_nocturno"],
    }


def _bs(x: float) -> str:
    return f"Bs {x:.2f}"


def full_price_summary(
    *,
    pickup_bs: float,
    num_items: int = 1,
    immediate: bool = False,
    delivery_bs: float | None = None,
    credits_used: int | None = None,
    credits_left: int | None = None,
    seller_name: str = "",
) -> dict:
    """Precio TOTAL del envío completo (recojo + servicio Saturna + entrega), con desglose para vendedor y cliente.

    - Recojo: lo paga el vendedor al repartidor.
    - Servicio Saturna: en prepago se descuenta en créditos (1 crédito = 1 paquete); en modo comisión ya va dentro
      del recojo.
    - Entrega: en envío inmediato la paga el cliente al recibir; en modo paquetería es opcional (si el cliente pide
      que se la lleven a casa) y se muestra como referencia por paquete.
    """
    from app.core.config import get_settings

    s = get_settings()
    n = max(1, int(num_items or 1))
    prepaid = prepaid_mode()
    if credits_used is None:
        extra = int(s.immediate_delivery_credits or 0) if immediate else 0
        credits_used = n + extra if prepaid else 0
    service_bs = round(credits_used * float(s.credit_price_bs), 2) if prepaid else 0.0
    if delivery_bs is None:
        if immediate:
            delivery_bs = 0.0
        else:
            delivery_bs = quote_delivery(vehicle_type="moto", zone="Centro", is_night=False)["desglose_bs"]["total"]
    delivery_total_bs = round(float(delivery_bs) * (1 if immediate else n), 2)
    seller_pays_bs = round(float(pickup_bs) + service_bs, 2)
    total_bs = round(seller_pays_bs + delivery_total_bs, 2)
    per_package_bs = round(total_bs / n, 2)
    who = seller_name or "tu vendedor"

    lines = [f"💰 Precio total de tu envío ({n} paquete{'s' if n > 1 else ''}):"]
    lines.append(f"• Recojo (le pagas al repartidor, efectivo o QR): {_bs(float(pickup_bs))}")
    if prepaid:
        saldo = f"; te quedan {credits_left}" if credits_left is not None else ""
        extra_txt = " (incluye 1 extra por envío inmediato)" if immediate and credits_used > n else ""
        lines.append(
            f"• Servicio Saturna: {credits_used} crédito{'s' if credits_used != 1 else ''}{extra_txt} × "
            f"{_bs(float(s.credit_price_bs))} = {_bs(service_bs)} (se descuenta de tus créditos prepagados{saldo})"
        )
    else:
        lines.append("• Servicio Saturna: ya incluido en el recojo")
    if immediate:
        lines.append(f"• Entrega a tu cliente: {_bs(float(delivery_bs))} (la paga tu cliente al recibir)")
    else:
        lines.append(
            f"• Entrega a domicilio desde la paquetería: aprox. {_bs(float(delivery_bs))} por paquete, la paga tu "
            "cliente solo si pide que se la lleven (si la recoge en la paquetería no paga nada más)"
        )
    puerta = "" if immediate else " puerta a puerta"
    lines.append(
        f"🧾 Total{puerta}: {_bs(total_bs)} → {_bs(per_package_bs)} por paquete. "
        f"Tú pones {_bs(seller_pays_bs)}"
        + (f" ({_bs(float(pickup_bs))} al repartidor + {_bs(service_bs)} en créditos)" if service_bs > 0 else "")
        + (f" y tu cliente {_bs(delivery_total_bs)}." if delivery_total_bs > 0 else ".")
    )

    buyer_text = (
        f"El envío completo cuesta {_bs(total_bs)}: {who} ya paga el recojo y el servicio ({_bs(seller_pays_bs)}) "
        f"y tú pagas solo la entrega, {_bs(float(delivery_bs))}, al recibir (efectivo o QR)."
    )
    return {
        "recojo_bs": round(float(pickup_bs), 2),
        "servicio_saturna_bs": service_bs,
        "creditos_que_usa": credits_used,
        "precio_credito_bs": float(s.credit_price_bs) if prepaid else 0.0,
        "entrega_bs": round(float(delivery_bs), 2),
        "entrega_es_opcional": not immediate,
        "paga_vendedor_bs": seller_pays_bs,
        "paga_cliente_bs": delivery_total_bs,
        "total_envio_completo_bs": total_bs,
        "por_paquete_bs": per_package_bs,
        "texto_vendedor": "\n".join(lines),
        "texto_cliente": buyer_text,
    }
