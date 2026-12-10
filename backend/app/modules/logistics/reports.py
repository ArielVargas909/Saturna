"""Informes económicos exclusivos del Super Usuario (diario, semanal, mensual, anual) + exportación CSV y PDF."""
import csv
import io
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import to_local, today_start_utc, utcnow
from app.modules.logistics import credits as credits_mod
from app.modules.logistics.models import (
    DeliveryRequest,
    PickupRequest,
    PlatformCommission,
    SellerCreditEntry,
)

PERIOD_DAYS = {
    "diario": 0,
    "semanal": 6,
    "mensual": 29,
    "anual": 364,
}


def _period_bounds(period: str) -> tuple[str, datetime, datetime]:
    p = period if period in PERIOD_DAYS else "diario"
    start = today_start_utc() - timedelta(days=PERIOD_DAYS[p])
    end = utcnow() + timedelta(seconds=1)
    return p, start, end


def build_economic_report(db: Session, period: str = "diario") -> dict:
    """Construye el informe económico completo (EXCLUSIVO Super Usuario)."""
    p, start, end = _period_bounds(period)
    rate = float(get_settings().internal_usd_bob_rate or 12.10)

    commissions = db.scalars(
        select(PlatformCommission)
        .where(PlatformCommission.created_at >= start, PlatformCommission.created_at <= end)
        .order_by(PlatformCommission.created_at.desc())
    ).all()
    pickups = db.scalars(
        select(PickupRequest).where(PickupRequest.created_at >= start, PickupRequest.created_at <= end)
    ).all()
    deliveries = db.scalars(
        select(DeliveryRequest).where(DeliveryRequest.created_at >= start, DeliveryRequest.created_at <= end)
    ).all()

    comm_pickup_bs = sum(float(c.commission_bs) for c in commissions if c.order_kind == "recojo")
    comm_delivery_bs = sum(float(c.commission_bs) for c in commissions if c.order_kind == "entrega")
    comm_total_bs = round(comm_pickup_bs + comm_delivery_bs, 2)

    # Prepago: lo que Saturna cobra a vendedores son los créditos vendidos (efectivo recibido)
    # y los créditos gastados (paquetes efectivamente enviados).
    credit_rows = db.scalars(
        select(SellerCreditEntry).where(SellerCreditEntry.created_at >= start, SellerCreditEntry.created_at <= end)
    ).all()
    credits_sold_bs = round(sum(float(e.amount_bs or 0) for e in credit_rows if e.reason == "compra"), 2)
    credits_used = sum(-int(e.delta) for e in credit_rows if e.reason == "consumo") - sum(
        int(e.delta) for e in credit_rows if e.reason == "devolucion"
    )
    credits_used_bs = round(credits_used * float(get_settings().credit_price_bs), 2)
    credits_gift = sum(int(e.delta) for e in credit_rows if e.reason == "bienvenida")
    billing_mode = "prepago" if credits_mod.prepaid_mode() else "comision"
    income_bs = round(comm_total_bs + (credits_sold_bs if billing_mode == "prepago" else 0.0), 2)

    gross_pickup_bs = sum(float(r.total_bs) for r in pickups)
    gross_delivery_bs = sum(float(r.total_bs) for r in deliveries)
    gross_total_bs = round(gross_pickup_bs + gross_delivery_bs, 2)
    total_orders = len(pickups) + len(deliveries)
    avg_ticket_bs = round(gross_total_bs / total_orders, 2) if total_orders else 0.0

    # Facturación / movimiento por paquetería aliada
    partner_agg: dict[str, dict] = defaultdict(
        lambda: {
            "paqueteria": "",
            "pedidos": 0,
            "facturacion_paqueteria_bs": 0.0,
            "volumen_total_bs": 0.0,
            "comision_plataforma_bs": 0.0,
        }
    )
    for r in pickups:
        name = r.destination_center_name or "Sin definir"
        row = partner_agg[name]
        row["paqueteria"] = name
        row["pedidos"] += 1
        row["facturacion_paqueteria_bs"] = round(row["facturacion_paqueteria_bs"] + float(r.center_fee_bs), 2)
        row["volumen_total_bs"] = round(row["volumen_total_bs"] + float(r.total_bs), 2)
        row["comision_plataforma_bs"] = round(row["comision_plataforma_bs"] + float(r.platform_commission_bs), 2)

    # Margen y volumen por zona
    zone_agg: dict[str, dict] = defaultdict(
        lambda: {"zona": "", "pedidos": 0, "volumen_bs": 0.0, "comision_bs": 0.0, "margen_pct": 0.0}
    )
    for r in pickups:
        z = r.pickup_zone or "Centro"
        zr = zone_agg[z]
        zr["zona"] = z
        zr["pedidos"] += 1
        zr["volumen_bs"] = round(zr["volumen_bs"] + float(r.total_bs), 2)
        zr["comision_bs"] = round(zr["comision_bs"] + float(r.platform_commission_bs), 2)
    for d in deliveries:
        z = d.delivery_zone or "Centro"
        zr = zone_agg[z]
        zr["zona"] = z
        zr["pedidos"] += 1
        zr["volumen_bs"] = round(zr["volumen_bs"] + float(d.total_bs), 2)
        zr["comision_bs"] = round(zr["comision_bs"] + float(d.platform_commission_bs), 2)
    for zr in zone_agg.values():
        zr["margen_pct"] = round((zr["comision_bs"] / zr["volumen_bs"]) * 100.0, 2) if zr["volumen_bs"] > 0 else 0.0

    # Serie diaria para gráficos/tablas
    daily_agg: dict[str, dict] = defaultdict(
        lambda: {"fecha": "", "comision_recojo_bs": 0.0, "comision_entrega_bs": 0.0, "comision_total_bs": 0.0, "operaciones": 0}
    )
    for c in commissions:
        day = to_local(c.created_at).strftime("%Y-%m-%d")
        dr = daily_agg[day]
        dr["fecha"] = day
        dr["operaciones"] += 1
        if c.order_kind == "recojo":
            dr["comision_recojo_bs"] = round(dr["comision_recojo_bs"] + float(c.commission_bs), 2)
        elif c.order_kind == "entrega":
            dr["comision_entrega_bs"] = round(dr["comision_entrega_bs"] + float(c.commission_bs), 2)
        dr["comision_total_bs"] = round(dr["comision_recojo_bs"] + dr["comision_entrega_bs"], 2)

    return {
        "periodo": p,
        "desde_bo": to_local(start).strftime("%Y-%m-%d %H:%M"),
        "hasta_bo": to_local(end).strftime("%Y-%m-%d %H:%M"),
        "moneda": "Bs",
        "resumen": {
            "modo_cobro": billing_mode,
            "creditos_vendidos_bs": credits_sold_bs,
            "creditos_usados": credits_used,
            "creditos_usados_bs": credits_used_bs,
            "creditos_regalados": credits_gift,
            "ingresos_saturna_bs": income_bs,
            "ingresos_saturna_usd_ref": round(income_bs / rate, 2),
            "comisiones_recojo_bs": round(comm_pickup_bs, 2),
            "comisiones_entrega_bs": round(comm_delivery_bs, 2),
            "comisiones_total_bs": comm_total_bs,
            "comisiones_total_usd_ref": round(comm_total_bs / rate, 2),
            "tipo_cambio_interno_ref": rate,
            "cantidad_comisiones": len(commissions),
            "volumen_recojos": len(pickups),
            "volumen_entregas": len(deliveries),
            "volumen_total_pedidos": total_orders,
            "facturacion_bruta_bs": gross_total_bs,
            "ticket_promedio_bs": avg_ticket_bs,
        },
        "por_paqueteria_aliada": sorted(partner_agg.values(), key=lambda x: x["volumen_total_bs"], reverse=True),
        "por_zona": sorted(zone_agg.values(), key=lambda x: x["volumen_bs"], reverse=True),
        "serie_diaria": sorted(daily_agg.values(), key=lambda x: x["fecha"]),
    }


def report_to_csv(report: dict) -> bytes:
    """Genera un CSV (UTF-8 con BOM para Excel) del informe económico del Super Usuario."""
    buf = io.StringIO()
    w = csv.writer(buf)
    r = report["resumen"]
    w.writerow(["INFORME ECONOMICO SATURNA (SUPER USUARIO)"])
    w.writerow(["Periodo", report["periodo"], "Desde (Bolivia)", report["desde_bo"], "Hasta (Bolivia)", report["hasta_bo"]])
    w.writerow([])
    w.writerow(["RESUMEN"])
    w.writerow(["Modo de cobro", r["modo_cobro"]])
    w.writerow(["Ingresos Saturna (Bs)", r["ingresos_saturna_bs"]])
    w.writerow(["Creditos vendidos (Bs)", r["creditos_vendidos_bs"]])
    w.writerow(["Creditos usados (paquetes)", r["creditos_usados"]])
    w.writerow(["Comisiones Recojo (Bs)", r["comisiones_recojo_bs"]])
    w.writerow(["Comisiones Entrega (Bs)", r["comisiones_entrega_bs"]])
    w.writerow(["Comisiones Totales (Bs)", r["comisiones_total_bs"]])
    w.writerow(["Referencia Interna USD", r["comisiones_total_usd_ref"]])
    w.writerow(["Volumen Recojos", r["volumen_recojos"]])
    w.writerow(["Volumen Entregas", r["volumen_entregas"]])
    w.writerow(["Total Pedidos", r["volumen_total_pedidos"]])
    w.writerow(["Facturacion Bruta (Bs)", r["facturacion_bruta_bs"]])
    w.writerow(["Ticket Promedio (Bs)", r["ticket_promedio_bs"]])
    w.writerow([])
    w.writerow(["FACTURACION POR PAQUETERIA ALIADA"])
    w.writerow(["Paqueteria", "Pedidos", "Tarifa Paqueteria (Bs)", "Volumen Total (Bs)", "Comision Plataforma (Bs)"])
    for row in report["por_paqueteria_aliada"]:
        w.writerow([
            row["paqueteria"],
            row["pedidos"],
            row["facturacion_paqueteria_bs"],
            row["volumen_total_bs"],
            row["comision_plataforma_bs"],
        ])
    w.writerow([])
    w.writerow(["MARGEN POR ZONA"])
    w.writerow(["Zona", "Pedidos", "Volumen (Bs)", "Comision (Bs)", "Margen (%)"])
    for z in report["por_zona"]:
        w.writerow([z["zona"], z["pedidos"], z["volumen_bs"], z["comision_bs"], z["margen_pct"]])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _pdf_escape(text: str) -> str:
    clean = (
        text.encode("latin-1", "replace")
        .decode("latin-1")
        .replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )
    return clean


def report_to_pdf(report: dict) -> bytes:
    """Genera un PDF 1.4 limpio en Python puro (sin dependencias nativas) con el informe económico."""
    r = report["resumen"]
    lines = [
        f"SATURNA - INFORME ECONOMICO ({report['periodo'].upper()})",
        f"Rango (America/La_Paz): {report['desde_bo']} a {report['hasta_bo']}",
        "-" * 74,
        f"Modo de cobro:        {r['modo_cobro']}",
        f"INGRESOS SATURNA:     Bs {r['ingresos_saturna_bs']:.2f}  (Ref. interna: USD {r['ingresos_saturna_usd_ref']:.2f})",
        f"Creditos vendidos:    Bs {r['creditos_vendidos_bs']:.2f} | Creditos usados: {r['creditos_usados']} paquetes",
        f"Comisiones recojo:    Bs {r['comisiones_recojo_bs']:.2f}",
        f"Comisiones entrega:   Bs {r['comisiones_entrega_bs']:.2f}",
        f"COMISIONES TOTALES:   Bs {r['comisiones_total_bs']:.2f}  (Ref. interna: USD {r['comisiones_total_usd_ref']:.2f})",
        f"Pedidos totales:      {r['volumen_total_pedidos']} "
        f"(Recojos: {r['volumen_recojos']} | Entregas: {r['volumen_entregas']})",
        f"Facturacion bruta:    Bs {r['facturacion_bruta_bs']:.2f} | Ticket promedio: Bs {r['ticket_promedio_bs']:.2f}",
        "",
        "FACTURACION POR PAQUETERIA ALIADA:",
    ]
    if report["por_paqueteria_aliada"]:
        for p in report["por_paqueteria_aliada"][:15]:
            lines.append(
                f"  - {p['paqueteria'][:32]}: {p['pedidos']} ped. | Vol Bs {p['volumen_total_bs']:.2f} "
                f"| Com Bs {p['comision_plataforma_bs']:.2f}"
            )
    else:
        lines.append("  (Sin movimientos en este periodo)")
    lines.append("")
    lines.append("MARGEN POR ZONA:")
    if report["por_zona"]:
        for z in report["por_zona"][:15]:
            lines.append(
                f"  - {z['zona'][:24]}: {z['pedidos']} ped. | Vol Bs {z['volumen_bs']:.2f} "
                f"| Com Bs {z['comision_bs']:.2f} ({z['margen_pct']:.1f}%)"
            )
    else:
        lines.append("  (Sin datos por zona en este periodo)")

    content_cmds = ["BT", "/F1 10 Tf", "42 780 Td", "14 TL"]
    for idx, line in enumerate(lines[:50]):
        prefix = "" if idx == 0 else "T* "
        content_cmds.append(f"{prefix}({_pdf_escape(line)}) Tj")
    content_cmds.append("ET")
    stream = "\n".join(content_cmds).encode("latin-1", "replace")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream\nendobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def revenue_model(db: Session, period: str = "mensual") -> dict:
    """Qué cobra Saturna, quién lo paga, a dónde va el dinero y cuánto entró en el periodo (Super Usuario)."""
    from app.core.plans import PLANS
    from app.models import Tenant
    from app.modules.logistics import pricing

    s = get_settings()
    prepaid = credits_mod.prepaid_mode()
    rep = build_economic_report(db, period)
    r = rep["resumen"]
    tenants = db.scalars(select(Tenant).where(Tenant.status == "active")).all()
    subs = {k: sum(1 for t in tenants if t.plan == k) for k in ("basic", "premium")}
    subs_bs = round(sum(n * float(PLANS[k]["price_bs"]) for k, n in subs.items()), 2)

    packs_txt = ", ".join(f"{p['creditos']} por Bs {p['precio_bs']:.0f}" for p in credits_mod.packs())
    cobros_saturna = []
    if prepaid:
        cobros_saturna.append(
            {
                "concepto": "Créditos prepagados (1 crédito = 1 paquete)",
                "monto": f"Bs {s.credit_price_bs:.2f} por paquete · paquetes: {packs_txt}",
                "quien_paga": "Vendedor, por adelantado",
                "como": "Paga con el QR de Saturna y manda el comprobante; la central carga los créditos aquí.",
                "va_a": "Saturna (cuenta de Saturna)",
            }
        )
        if s.immediate_delivery_credits:
            cobros_saturna.append(
                {
                    "concepto": "Envío inmediato (vendedor → cliente)",
                    "monto": f"+{s.immediate_delivery_credits} crédito por pedido",
                    "quien_paga": "Vendedor (de sus créditos)",
                    "como": "Se descuenta solo al crear el pedido.",
                    "va_a": "Saturna",
                }
            )
        cobros_saturna.append(
            {
                "concepto": "Comisión por entrega a domicilio desde la paquetería",
                "monto": f"Bs {s.commission_delivery_bs:.2f} por entrega",
                "quien_paga": "Paquetería aliada",
                "como": "Se factura a la paquetería a fin de mes (el repartidor no maneja dinero de Saturna).",
                "va_a": "Saturna",
            }
        )
    else:
        cobros_saturna += [
            {
                "concepto": "Comisión por recojo",
                "monto": f"Bs {s.commission_pickup_bs:.2f} por recojo",
                "quien_paga": "Vendedor (va dentro del precio que paga al repartidor)",
                "como": "El repartidor la cobra y luego la liquida a Saturna.",
                "va_a": "Saturna",
            },
            {
                "concepto": "Comisión por entrega a domicilio",
                "monto": f"Bs {s.commission_delivery_bs:.2f} por entrega",
                "quien_paga": "Cliente (va dentro del precio de la entrega)",
                "como": "El repartidor la cobra y luego la liquida a Saturna.",
                "va_a": "Saturna",
            },
        ]
    cobros_saturna.append(
        {
            "concepto": "Suscripción de paqueterías (opcional)",
            "monto": f"Básico Bs {PLANS['basic']['price_bs']}/mes · Premium Bs {PLANS['premium']['price_bs']}/mes",
            "quien_paga": "Paquetería aliada",
            "como": "Mensual; el plan Gratuito no paga.",
            "va_a": "Saturna",
        }
    )
    no_es_de_saturna = [
        {
            "concepto": "Tarifa del recojo",
            "monto": f"desde Bs {pricing.PICKUP_BASE_LOCAL_BS:.2f} (local) / Bs {pricing.PICKUP_BASE_HOME_BS:.2f} "
            f"(domicilio) + Bs {pricing.PICKUP_EXTRA_ITEM_BS:.2f} por paquete extra",
            "quien_paga": "Vendedor",
            "va_a": "Repartidor (efectivo o QR)",
        },
        {
            "concepto": "Tarifa de la entrega a domicilio",
            "monto": f"desde Bs {pricing.DELIVERY_BASE_MOTO_BS:.2f} en moto / Bs {pricing.DELIVERY_BASE_BIKE_BS:.2f} en "
            f"bici + Bs {pricing.DELIVERY_DISTANCE_PER_KM_BS:.2f}/km",
            "quien_paga": "Cliente",
            "va_a": "Repartidor (efectivo o QR)",
        },
    ]
    credits_bs = r["creditos_vendidos_bs"] if prepaid else 0.0
    total = round(credits_bs + r["comisiones_entrega_bs"] + r["comisiones_recojo_bs"], 2)
    ingresos = [
        {"concepto": "Créditos vendidos a vendedores", "monto_bs": credits_bs},
        {"concepto": "Comisión por entregas a domicilio", "monto_bs": r["comisiones_entrega_bs"]},
    ]
    if r["comisiones_recojo_bs"] > 0 or not prepaid:
        ingresos.append(
            {
                "concepto": "Comisión por recojos" + (" (pedidos del modelo anterior)" if prepaid else ""),
                "monto_bs": r["comisiones_recojo_bs"],
            }
        )
    return {
        "modo_cobro": "prepago" if prepaid else "comision",
        "periodo": rep["periodo"],
        "desde_bo": rep["desde_bo"],
        "hasta_bo": rep["hasta_bo"],
        "resumen_simple": (
            "Saturna gana vendiendo créditos a los vendedores (cada paquete enviado gasta 1 crédito) y cobrando "
            "una comisión por cada entrega a domicilio a la paquetería. El repartidor se queda con su tarifa completa."
            if prepaid
            else "Saturna gana una comisión fija por cada recojo y cada entrega, que el repartidor cobra y luego liquida."
        ),
        "cobros_saturna": cobros_saturna,
        "dinero_que_no_es_de_saturna": no_es_de_saturna,
        "ingresos_periodo": ingresos,
        "ingresos_total_bs": total,
        "suscripciones_activas": {"basico": subs["basic"], "premium": subs["premium"], "mensual_bs": subs_bs},
        "creditos_regalados": r["creditos_regalados"],
        "creditos_usados": r["creditos_usados"],
        "creditos_usados_bs": r["creditos_usados_bs"],
    }
