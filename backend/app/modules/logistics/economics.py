"""Modelo de viabilidad económica de Saturna (unit economics y punto de equilibrio).

Ingresos de la plataforma, según BILLING_MODE:
- prepago (recomendado): el vendedor compra créditos por QR antes del recojo (1 crédito = 1 paquete, CREDIT_PRICE_BS).
  La comisión de entrega a domicilio desde la paquetería se le factura a la paquetería. Saturna no toca el dinero
  del repartidor, así que no hay deuda ni pérdidas por cobranza.
- comision (anterior): Bs 3 por recojo y Bs 3 por entrega dentro del total que cobra el repartidor en efectivo;
  el repartidor le debe la comisión a Saturna (riesgo de cobranza BAD_DEBT_RATE).
- Opcional: suscripción mensual de paqueterías (planes de `app/core/plans.py`).

Costos variables por recojo (configurables en .env):
- WhatsApp: desde el 1-oct-2026 Meta cobra en Bolivia USD 0,0113 por mensaje de utilidad Y por cada respuesta de
  servicio dentro de las 24 h (después de 1.000 respuestas gratis al mes por número).
- Mensajes procesados por el modelo de IA.
- Impuestos sobre lo que factura Saturna: IVA 13 % e IT 3 %.
Costos fijos: hosting, base de datos, contador/facturación (COST_FIXED_MONTHLY_BS) + pago al equipo.

Todos los supuestos se devuelven junto al resultado para que se vean (y se discutan) en la feria.
"""
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.plans import PLANS
from app.core.timeutil import utcnow
from app.models import Tenant
from app.modules.logistics.models import PlatformCommission, SellerCreditEntry

DELIVERY_MESSAGES = 2.0  # repartidor asignado + entrega completada
MODES = ("prepago", "comision")


def _r(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def assumptions() -> dict:
    s = get_settings()
    rate = float(s.internal_usd_bob_rate or 11.96)
    return {
        "modo_cobro": s.billing_mode,
        "precio_credito_por_paquete_bs": s.credit_price_bs,
        "creditos_extra_envio_inmediato": s.immediate_delivery_credits,
        "comision_recojo_bs": float(s.commission_pickup_bs),
        "comision_entrega_bs": float(s.commission_delivery_bs),
        "tipo_cambio_bs_usd": rate,
        "costo_mensaje_whatsapp_bs": round(s.cost_whatsapp_template_usd * rate, 4),
        "costo_respuesta_servicio_whatsapp_bs": round(s.cost_whatsapp_service_usd * rate, 4),
        "respuestas_servicio_gratis_mes": s.whatsapp_free_service_messages,
        "respuestas_bot_por_recojo": s.whatsapp_service_per_pickup,
        "plantillas_por_recojo": s.whatsapp_templates_per_pickup,
        "plantillas_por_paquete": s.whatsapp_templates_per_package,
        "avisos_a_repartidores_por_pedido": s.offer_notify_couriers,
        "mensajes_por_entrega": DELIVERY_MESSAGES,
        "costo_mensaje_ia_bs": round(s.cost_llm_message_usd * rate, 4),
        "mensajes_ia_por_pedido": s.ai_messages_per_order,
        "iva": s.tax_iva_rate,
        "it": s.tax_it_rate,
        "perdida_cobranza_efectivo": s.bad_debt_rate,
        "costo_fijo_mensual_bs": s.cost_fixed_monthly_bs,
        "precio_plan_basico_bs": PLANS["basic"]["price_bs"],
        "precio_plan_premium_bs": PLANS["premium"]["price_bs"],
    }


def _taxes(gross: float, a: dict) -> float:
    """IVA (precio con IVA incluido) + IT sobre lo facturado."""
    return gross * (a["iva"] / (1 + a["iva"]) + a["it"])


def unit_economics(mode: str | None = None, packages_per_pickup: float = 2.0, delivery_share: float = 0.3) -> dict:
    """Contribución por recojo (a escala, sin el tramo gratis de WhatsApp)."""
    a = assumptions()
    mode = mode if mode in MODES else a["modo_cobro"]
    pkgs = max(1.0, float(packages_per_pickup or 1))
    deliveries = pkgs * max(0.0, min(1.0, float(delivery_share or 0)))

    if mode == "prepago":
        gross = pkgs * a["precio_credito_por_paquete_bs"] + deliveries * a["comision_entrega_bs"]
        bad_debt = 0.0
    else:
        gross = a["comision_recojo_bs"] + deliveries * a["comision_entrega_bs"]
        bad_debt = gross * a["perdida_cobranza_efectivo"]

    service_msgs = a["respuestas_bot_por_recojo"]
    other_msgs = (
        a["plantillas_por_recojo"]
        + a["plantillas_por_paquete"] * pkgs
        + a["avisos_a_repartidores_por_pedido"] * (1 + deliveries)
        + a["mensajes_por_entrega"] * deliveries
    )
    wa = service_msgs * a["costo_respuesta_servicio_whatsapp_bs"] + other_msgs * a["costo_mensaje_whatsapp_bs"]
    ai = a["costo_mensaje_ia_bs"] * a["mensajes_ia_por_pedido"]
    taxes = _taxes(gross, a)
    contribution = gross - taxes - wa - ai - bad_debt
    return {
        "modo": mode,
        "ingreso_bruto_por_recojo_bs": _r(gross),
        "impuestos_bs": _r(taxes),
        "mensajes_whatsapp": round(service_msgs + other_msgs, 1),
        "whatsapp_bs": _r(wa),
        "ia_bs": _r(ai),
        "cobranza_perdida_bs": _r(bad_debt),
        "costo_variable_recojo_bs": _r(wa + ai + bad_debt),
        "contribucion_por_recojo_bs": _r(contribution),
        # alias usados por pantallas anteriores
        "margen_recojo_bs": _r(contribution),
        "margen_por_recojo_con_entregas_bs": _r(contribution),
        "_service_msgs": service_msgs,
        "_service_unit_bs": a["costo_respuesta_servicio_whatsapp_bs"],
    }


def simulate(
    *,
    pickups_per_month: int = 300,
    packages_per_pickup: float = 2.0,
    delivery_share: float = 0.3,
    basic_subscriptions: int = 0,
    premium_subscriptions: int = 0,
    team_cost_bs: float = 0.0,
    billing_mode: str | None = None,
) -> dict:
    """Proyección mensual: ingresos, impuestos, costos, utilidad y punto de equilibrio en recojos por mes."""
    a = assumptions()
    mode = billing_mode if billing_mode in MODES else a["modo_cobro"]
    pickups = max(0, int(pickups_per_month))
    deliveries = pickups * packages_per_pickup * max(0.0, min(1.0, delivery_share))
    u = unit_economics(mode, packages_per_pickup, delivery_share)

    service_income = pickups * u["ingreso_bruto_por_recojo_bs"]
    subs_income = basic_subscriptions * a["precio_plan_basico_bs"] + premium_subscriptions * a["precio_plan_premium_bs"]
    taxes = _taxes(service_income + subs_income, a)
    # Las primeras respuestas de servicio del mes son gratis en WhatsApp
    free_saving = min(pickups * u["_service_msgs"], a["respuestas_servicio_gratis_mes"]) * u["_service_unit_bs"]
    variable = pickups * u["costo_variable_recojo_bs"] - free_saving
    fixed = a["costo_fijo_mensual_bs"] + max(0.0, float(team_cost_bs or 0))
    profit = service_income + subs_income - taxes - variable - fixed

    per = u["contribucion_por_recojo_bs"]
    net_subs = subs_income - _taxes(subs_income, a)

    def _orders_to_cover(amount: float) -> int | None:
        return None if per <= 0 else int(-(-max(0.0, amount) // per))

    comparison = []
    for m in MODES:
        um = unit_economics(m, packages_per_pickup, delivery_share)
        pm = um["contribucion_por_recojo_bs"]
        comparison.append(
            {
                "modo": m,
                "ingreso_bruto_por_recojo_bs": um["ingreso_bruto_por_recojo_bs"],
                "contribucion_por_recojo_bs": pm,
                "punto_equilibrio_recojos_mes": None if pm <= 0 else int(-(-max(0.0, fixed - net_subs) // pm)),
                "riesgo_cobranza": m == "comision",
            }
        )
    public_u = {k: v for k, v in u.items() if not k.startswith("_")}
    return {
        "modo_cobro": mode,
        "supuestos": a,
        "por_pedido": {**public_u, "margen_entrega_bs": 0.0},
        "entrada": {
            "recojos_mes": pickups,
            "paquetes_por_recojo": packages_per_pickup,
            "porcentaje_entrega_domicilio": delivery_share,
            "suscripciones_basico": basic_subscriptions,
            "suscripciones_premium": premium_subscriptions,
            "costo_equipo_bs": max(0.0, float(team_cost_bs or 0)),
        },
        "mensual": {
            "entregas_domicilio": _r(deliveries),
            "ingreso_servicio_bs": _r(service_income),
            "ingreso_comisiones_bs": _r(service_income),
            "ingreso_suscripciones_bs": _r(subs_income),
            "impuestos_bs": _r(taxes),
            "costo_variable_bs": _r(variable),
            "costo_fijo_bs": _r(fixed),
            "utilidad_bs": _r(profit),
        },
        "punto_equilibrio_recojos_mes": _orders_to_cover(fixed - net_subs),
        "punto_equilibrio_sin_suscripciones": _orders_to_cover(fixed),
        "comparacion_modelos": comparison,
        "viable": profit >= 0,
    }


def actual_month(db: Session, now: datetime | None = None) -> dict:
    """Resultado real del mes en curso: créditos consumidos, comisiones registradas y planes activos."""
    now = now or utcnow()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = db.execute(
        select(PlatformCommission.order_kind, func.count(PlatformCommission.id), func.sum(PlatformCommission.commission_bs))
        .where(PlatformCommission.created_at >= start)
        .group_by(PlatformCommission.order_kind)
    ).all()
    by_kind = {kind: (int(n or 0), float(total or 0)) for kind, n, total in rows}
    credit_rows = dict(
        db.execute(
            select(SellerCreditEntry.reason, func.coalesce(func.sum(SellerCreditEntry.amount_bs), 0))
            .where(SellerCreditEntry.created_at >= start)
            .group_by(SellerCreditEntry.reason)
        ).all()
    )
    credits_used_bs = float(credit_rows.get("consumo", 0) or 0)
    credits_sold_bs = float(credit_rows.get("compra", 0) or 0)
    plans = dict(
        db.execute(select(Tenant.plan, func.count(Tenant.id)).where(Tenant.status == "active").group_by(Tenant.plan)).all()
    )
    pickups, pickup_income = by_kind.get("recojo", (0, 0.0))
    deliveries, delivery_income = by_kind.get("entrega", (0, 0.0))
    a = assumptions()
    u = unit_economics()
    subs_income = (
        int(plans.get("basic", 0)) * a["precio_plan_basico_bs"]
        + int(plans.get("premium", 0)) * a["precio_plan_premium_bs"]
    )
    income = pickup_income + delivery_income + credits_used_bs + subs_income
    taxes = _taxes(income, a)
    variable = pickups * u["costo_variable_recojo_bs"]
    profit = income - taxes - variable - a["costo_fijo_mensual_bs"]
    return {
        "mes": start.strftime("%Y-%m"),
        "recojos": pickups,
        "entregas": deliveries,
        "ingreso_comisiones_bs": _r(pickup_income + delivery_income),
        "ingreso_creditos_consumidos_bs": _r(credits_used_bs),
        "creditos_vendidos_bs": _r(credits_sold_bs),
        "ingreso_suscripciones_bs": _r(subs_income),
        "impuestos_bs": _r(taxes),
        "costo_variable_estimado_bs": _r(variable),
        "costo_fijo_bs": _r(a["costo_fijo_mensual_bs"]),
        "utilidad_estimada_bs": _r(profit),
        "paqueterias_por_plan": {k: int(v) for k, v in plans.items()},
    }
