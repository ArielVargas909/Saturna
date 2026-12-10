"""Modelo de viabilidad económica de Saturna (unit economics y punto de equilibrio).

Ingresos de la plataforma:
- Comisión por recojo (primera milla) y por entrega a domicilio (última milla), cobrada dentro del total al cliente.
- Suscripción mensual de paqueterías (planes Básico y Premium de `app/core/plans.py`).

Costos variables por pedido (estimados, configurables en .env):
- Mensajes de plantilla de WhatsApp iniciados por la empresa (las respuestas dentro de la ventana de 24 h no se cobran).
- Mensajes procesados por el modelo de IA.
Costos fijos: hosting, base de datos y dominio (COST_FIXED_MONTHLY_BS).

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
from app.modules.logistics import pricing
from app.modules.logistics.models import PlatformCommission

DELIVERY_TEMPLATES = 2.0  # repartidor asignado + entrega completada


def _r(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def assumptions() -> dict:
    s = get_settings()
    rate = float(s.internal_usd_bob_rate or 12.10)
    return {
        "comision_recojo_bs": float(pricing.commission_pickup_bs()),
        "comision_entrega_bs": float(pricing.commission_delivery_bs()),
        "tipo_cambio_bs_usd": rate,
        "costo_plantilla_whatsapp_bs": _r(s.cost_whatsapp_template_usd * rate),
        "costo_mensaje_ia_bs": round(s.cost_llm_message_usd * rate, 4),
        "plantillas_por_recojo": s.whatsapp_templates_per_pickup,
        "plantillas_por_paquete": s.whatsapp_templates_per_package,
        "plantillas_por_entrega": DELIVERY_TEMPLATES,
        "mensajes_ia_por_pedido": s.ai_messages_per_order,
        "costo_fijo_mensual_bs": s.cost_fixed_monthly_bs,
        "precio_plan_basico_bs": PLANS["basic"]["price_bs"],
        "precio_plan_premium_bs": PLANS["premium"]["price_bs"],
    }


def unit_costs(packages_per_order: float = 1.0) -> dict:
    a = assumptions()
    tpl = a["costo_plantilla_whatsapp_bs"]
    ai = a["costo_mensaje_ia_bs"] * a["mensajes_ia_por_pedido"]
    pickup_cost = (a["plantillas_por_recojo"] + a["plantillas_por_paquete"] * max(1.0, packages_per_order)) * tpl + ai
    delivery_cost = a["plantillas_por_entrega"] * tpl + ai / 2
    return {
        "costo_variable_recojo_bs": _r(pickup_cost),
        "costo_variable_entrega_bs": _r(delivery_cost),
        "margen_recojo_bs": _r(a["comision_recojo_bs"] - pickup_cost),
        "margen_entrega_bs": _r(a["comision_entrega_bs"] - delivery_cost),
    }


def simulate(
    *,
    pickups_per_month: int = 300,
    packages_per_pickup: float = 2.0,
    delivery_share: float = 0.3,
    basic_subscriptions: int = 2,
    premium_subscriptions: int = 1,
    team_cost_bs: float = 0.0,
) -> dict:
    """Proyección mensual: ingresos, costos, utilidad y punto de equilibrio en recojos por mes."""
    a = assumptions()
    u = unit_costs(packages_per_pickup)
    pickups = max(0, int(pickups_per_month))
    deliveries = pickups * packages_per_pickup * max(0.0, min(1.0, delivery_share))

    commission_income = pickups * a["comision_recojo_bs"] + deliveries * a["comision_entrega_bs"]
    subs_income = basic_subscriptions * a["precio_plan_basico_bs"] + premium_subscriptions * a["precio_plan_premium_bs"]
    variable_cost = pickups * (u["costo_variable_recojo_bs"]) + deliveries * u["costo_variable_entrega_bs"]
    fixed = a["costo_fijo_mensual_bs"] + max(0.0, float(team_cost_bs or 0))
    profit = commission_income + subs_income - variable_cost - fixed

    margin_per_pickup = u["margen_recojo_bs"] + packages_per_pickup * delivery_share * u["margen_entrega_bs"]
    def _orders_to_cover(amount: float) -> int | None:
        return None if margin_per_pickup <= 0 else int(-(-max(0.0, amount) // margin_per_pickup))

    return {
        "supuestos": a,
        "por_pedido": {**u, "margen_por_recojo_con_entregas_bs": _r(margin_per_pickup)},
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
            "ingreso_comisiones_bs": _r(commission_income),
            "ingreso_suscripciones_bs": _r(subs_income),
            "costo_variable_bs": _r(variable_cost),
            "costo_fijo_bs": _r(fixed),
            "utilidad_bs": _r(profit),
        },
        # Recojos al mes necesarios para cubrir costos fijos (+ equipo), con y sin ingresos por suscripción
        "punto_equilibrio_recojos_mes": _orders_to_cover(fixed - subs_income),
        "punto_equilibrio_sin_suscripciones": _orders_to_cover(fixed),
        "viable": profit >= 0,
    }


def actual_month(db: Session, now: datetime | None = None) -> dict:
    """Mismo modelo pero con los datos reales del mes en curso (comisiones registradas y planes activos)."""
    now = now or utcnow()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = db.execute(
        select(PlatformCommission.order_kind, func.count(PlatformCommission.id), func.sum(PlatformCommission.commission_bs))
        .where(PlatformCommission.created_at >= start)
        .group_by(PlatformCommission.order_kind)
    ).all()
    by_kind = {kind: (int(n or 0), float(total or 0)) for kind, n, total in rows}
    plans = dict(
        db.execute(select(Tenant.plan, func.count(Tenant.id)).where(Tenant.status == "active").group_by(Tenant.plan)).all()
    )
    pickups, pickup_income = by_kind.get("recojo", (0, 0.0))
    deliveries, delivery_income = by_kind.get("entrega", (0, 0.0))
    a = assumptions()
    u = unit_costs()
    subs_income = (
        int(plans.get("basic", 0)) * a["precio_plan_basico_bs"]
        + int(plans.get("premium", 0)) * a["precio_plan_premium_bs"]
    )
    variable = pickups * u["costo_variable_recojo_bs"] + deliveries * u["costo_variable_entrega_bs"]
    profit = pickup_income + delivery_income + subs_income - variable - a["costo_fijo_mensual_bs"]
    return {
        "mes": start.strftime("%Y-%m"),
        "recojos": pickups,
        "entregas": deliveries,
        "ingreso_comisiones_bs": _r(pickup_income + delivery_income),
        "ingreso_suscripciones_bs": _r(subs_income),
        "costo_variable_estimado_bs": _r(variable),
        "costo_fijo_bs": _r(a["costo_fijo_mensual_bs"]),
        "utilidad_estimada_bs": _r(profit),
        "paqueterias_por_plan": {k: int(v) for k, v in plans.items()},
    }
