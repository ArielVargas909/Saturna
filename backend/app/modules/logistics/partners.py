"""Directorio curado de paqueterías aliadas en La Paz (Módulo 5).

Regla estricta: la IA solo recomienda y cotiza paqueterías aliadas registradas en la tabla.
Nunca inventa precios de paqueterías desconocidas.
"""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.modules.logistics.models import PartnerPackageCenter, PartnerPrice
from app.modules.logistics.schemas import PartnerCreateIn, PartnerUpdateIn

CORREOS_DE_BOLIVIA_REF = {
    "nombre": "Correos de Bolivia",
    "tarifa_ventanilla_bs": 5.0,
    "peso_maximo_kg": 2.0,
    "es_aliada": False,
    "nota": "Referencia comparativa en ventanilla solo para paquetes ligeros hasta 2 kg.",
}


def find_partner_by_name(db: Session, name: str) -> PartnerPackageCenter | None:
    """Busca una paquetería aliada activa por nombre (exacto o coincidencia parcial única)."""
    from app.modules.logistics.intake_qr import _norm_name

    target = _norm_name(name)
    if len(target) < 3:
        return None
    rows = db.scalars(select(PartnerPackageCenter).where(PartnerPackageCenter.active.is_(True))).all()
    exact = [r for r in rows if _norm_name(r.name) == target]
    if len(exact) == 1:
        return exact[0]
    partial = [r for r in rows if target in _norm_name(r.name) or (_norm_name(r.name) and _norm_name(r.name) in target)]
    return partial[0] if len(partial) == 1 else None


def weight_tier_for_kg(weight_kg: float) -> str:
    w = float(weight_kg or 1.0)
    if w <= 2.0:
        return "1-2kg"
    if w <= 5.0:
        return "3-5kg"
    return "+5kg"


def serialize_partner(center: PartnerPackageCenter, tier: str | None = None) -> dict:
    prices = [
        {
            "weight_tier": p.weight_tier,
            "min_price_bs": float(p.min_price_bs),
            "max_price_bs": float(p.max_price_bs),
        }
        for p in center.prices
    ]
    out = {
        "id": center.id,
        "name": center.name,
        "zone": center.zone,
        "address": center.address,
        "opening_hours": center.opening_hours,
        "phone": center.phone,
        "active": center.active,
        "notes": center.notes,
        "prices": prices,
    }
    if tier:
        match = next((p for p in prices if p["weight_tier"] == tier), None)
        if match:
            out["precio_rango_peso"] = match
    return out


def list_partners(db: Session, *, active_only: bool = True, zone: str = "") -> list[PartnerPackageCenter]:
    stmt = select(PartnerPackageCenter).options(selectinload(PartnerPackageCenter.prices))
    if active_only:
        stmt = stmt.where(PartnerPackageCenter.active.is_(True))
    rows = db.scalars(stmt.order_by(PartnerPackageCenter.id)).all()
    if zone.strip():
        z = zone.strip().lower()
        exact = [r for r in rows if z in r.zone.lower()]
        if exact:
            return exact
    return rows


def recommend_partners(
    db: Session,
    *,
    zone: str = "",
    weight_kg: float = 1.0,
    requested_name: str = "",
) -> dict:
    """Recomienda exclusivamente paqueterías aliadas curadas; nunca inventa precios ajenos."""
    tier = weight_tier_for_kg(weight_kg)
    all_active = list_partners(db, active_only=True)

    non_partner_notice: str | None = None
    matched_partner: PartnerPackageCenter | None = None
    if requested_name.strip():
        q = requested_name.strip().lower()
        matched_partner = next((p for p in all_active if q in p.name.lower()), None)
        if matched_partner is None:
            non_partner_notice = (
                f"'{requested_name.strip()}' no es una paquetería aliada de nuestra red, por lo que no puedo "
                "cotizarte su tarifa. Si prefieres, igual podemos llevar tu paquete a tu paquetería de confianza "
                "o elegir una de nuestras aliadas verificadas con precios confirmados."
            )

    if matched_partner is not None:
        candidates = [matched_partner]
    else:
        z = zone.strip().lower()
        by_zone = [p for p in all_active if z and z in p.zone.lower()]
        candidates = by_zone if by_zone else all_active[:5]

    result: dict = {
        "rango_peso": tier,
        "peso_kg": round(float(weight_kg or 1.0), 2),
        "zona_buscada": zone or "La Paz",
        "aliadas": [serialize_partner(c, tier=tier) for c in candidates],
        "es_aliada_encontrada": matched_partner is not None if requested_name.strip() else bool(candidates),
    }
    if non_partner_notice:
        result["aviso_no_aliada"] = non_partner_notice
    if float(weight_kg or 1.0) <= 2.0:
        result["referencia_comparativa"] = CORREOS_DE_BOLIVIA_REF
    return result


def create_partner(db: Session, data: PartnerCreateIn, tenant_id: int | None = None) -> PartnerPackageCenter:
    dup = db.scalar(select(PartnerPackageCenter).where(PartnerPackageCenter.name == data.name.strip()))
    if dup is not None:
        raise HTTPException(409, "Ya existe una paquetería aliada con ese nombre")
    center = PartnerPackageCenter(
        tenant_id=tenant_id,
        name=data.name.strip(),
        zone=data.zone.strip(),
        address=data.address.strip(),
        opening_hours=data.opening_hours.strip(),
        phone=data.phone.strip(),
        notes=data.notes.strip(),
        active=data.active,
    )
    db.add(center)
    db.flush()
    for p in data.prices:
        if p.max_price_bs < p.min_price_bs:
            raise HTTPException(422, f"Precio máximo menor al mínimo en rango {p.weight_tier}")
        db.add(
            PartnerPrice(
                center_id=center.id,
                weight_tier=p.weight_tier,
                min_price_bs=p.min_price_bs,
                max_price_bs=p.max_price_bs,
            )
        )
    db.commit()
    return db.scalar(
        select(PartnerPackageCenter)
        .options(selectinload(PartnerPackageCenter.prices))
        .where(PartnerPackageCenter.id == center.id)
    )


def update_partner(db: Session, partner_id: int, data: PartnerUpdateIn) -> PartnerPackageCenter:
    center = db.scalar(
        select(PartnerPackageCenter)
        .options(selectinload(PartnerPackageCenter.prices))
        .where(PartnerPackageCenter.id == partner_id)
    )
    if center is None:
        raise HTTPException(404, "Paquetería aliada no encontrada")
    for field in ("name", "zone", "address", "opening_hours", "phone", "notes", "active"):
        val = getattr(data, field)
        if val is not None:
            setattr(center, field, val.strip() if isinstance(val, str) else val)
    if data.prices is not None:
        center.prices.clear()
        db.flush()
        for p in data.prices:
            if p.max_price_bs < p.min_price_bs:
                raise HTTPException(422, f"Precio máximo menor al mínimo en rango {p.weight_tier}")
            center.prices.append(
                PartnerPrice(
                    center_id=center.id,
                    weight_tier=p.weight_tier,
                    min_price_bs=p.min_price_bs,
                    max_price_bs=p.max_price_bs,
                )
            )
    db.commit()
    db.refresh(center)
    return center
