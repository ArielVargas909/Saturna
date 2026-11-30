"""Seed idempotente para el directorio de paqueterías aliadas de La Paz y un repartidor demo.

Uso (desde backend/): python -m scripts.seed_logistics
No borra ni modifica paquetes ni usuarios existentes.
"""
from decimal import Decimal

from sqlalchemy import select

from app.core.timeutil import utcnow
from app.db.base import Base
from app.db.session import SessionLocal, engine
from app.models import Tenant
from app.modules.logistics.models import Courier, CourierDocument, PartnerPackageCenter, PartnerPrice

PARTNERS = [
    {
        "name": "Paquetería Illimani (Centro)",
        "zone": "Centro",
        "address": "Av. 6 de Agosto 2170, La Paz",
        "opening_hours": "Lun-Sáb 09:00 a 19:30",
        "phone": "59170000001",
        "notes": "Aliada principal en radio urbano consolidado.",
        "prices": [
            ("1-2kg", Decimal("5.00"), Decimal("8.00")),
            ("3-5kg", Decimal("8.00"), Decimal("12.00")),
            ("+5kg", Decimal("12.00"), Decimal("18.00")),
        ],
    },
    {
        "name": "Punto Exprés Sopocachi",
        "zone": "Sopocachi",
        "address": "Av. Ecuador esq. Rosendo Gutiérrez, Sopocachi",
        "opening_hours": "Lun-Sáb 08:30 a 20:00",
        "phone": "59171200010",
        "notes": "Recepción rápida para vendedores de redes sociales.",
        "prices": [
            ("1-2kg", Decimal("5.00"), Decimal("7.00")),
            ("3-5kg", Decimal("8.00"), Decimal("11.00")),
            ("+5kg", Decimal("12.00"), Decimal("17.00")),
        ],
    },
    {
        "name": "Envíos Miraflores Sur",
        "zone": "Miraflores",
        "address": "Av. Saavedra 1420, Miraflores",
        "opening_hours": "Lun-Sáb 09:00 a 19:00",
        "phone": "59171200020",
        "notes": "Ideal para zona Miraflores y Hospitales.",
        "prices": [
            ("1-2kg", Decimal("5.00"), Decimal("8.00")),
            ("3-5kg", Decimal("9.00"), Decimal("13.00")),
            ("+5kg", Decimal("13.00"), Decimal("20.00")),
        ],
    },
    {
        "name": "Custodia San Pedro",
        "zone": "San Pedro",
        "address": "Calle Almirante Grau 310, San Pedro",
        "opening_hours": "Lun-Sáb 08:30 a 19:00",
        "phone": "59171200030",
        "notes": "Cercana a Plaza San Pedro y El Prado.",
        "prices": [
            ("1-2kg", Decimal("5.00"), Decimal("7.00")),
            ("3-5kg", Decimal("8.00"), Decimal("12.00")),
            ("+5kg", Decimal("12.00"), Decimal("18.00")),
        ],
    },
    {
        "name": "Hub San Jorge",
        "zone": "San Jorge",
        "address": "Av. Arce 2650, San Jorge",
        "opening_hours": "Lun-Vie 09:00 a 19:30, Sáb 09:00 a 14:00",
        "phone": "59171200040",
        "notes": "Atención corporativa y envíos a Zona Sur.",
        "prices": [
            ("1-2kg", Decimal("6.00"), Decimal("8.00")),
            ("3-5kg", Decimal("9.00"), Decimal("13.00")),
            ("+5kg", Decimal("14.00"), Decimal("20.00")),
        ],
    },
]


def seed_logistics() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        first_tenant = db.scalar(select(Tenant).order_by(Tenant.id))
        created_partners = 0
        for p in PARTNERS:
            existing = db.scalar(select(PartnerPackageCenter).where(PartnerPackageCenter.name == p["name"]))
            if existing is None:
                center = PartnerPackageCenter(
                    tenant_id=first_tenant.id if first_tenant else None,
                    name=p["name"],
                    zone=p["zone"],
                    address=p["address"],
                    opening_hours=p["opening_hours"],
                    phone=p["phone"],
                    notes=p["notes"],
                    active=True,
                )
                db.add(center)
                db.flush()
                for tier, lo, hi in p["prices"]:
                    db.add(PartnerPrice(center_id=center.id, weight_tier=tier, min_price_bs=lo, max_price_bs=hi))
                created_partners += 1

        demo_phone = "59179990001"
        courier = db.scalar(select(Courier).where(Courier.phone == demo_phone))
        if courier is None:
            now = utcnow()
            courier = Courier(
                phone=demo_phone,
                name="Carlos Quispe (Demo Moto)",
                vehicle_type="moto",
                zones=["Centro", "Miraflores", "Sopocachi", "San Pedro", "San Jorge"],
                status="activo",
                accepted_liability=True,
                avg_rating=4.9,
                rating_count=12,
                approved_at=now,
                notes="Repartidor verificado para demostración de 60 segundos.",
            )
            db.add(courier)
            db.flush()
            for doc_type in ("ci", "rejap", "vehiculo"):
                db.add(
                    CourierDocument(
                        courier_id=courier.id,
                        doc_type=doc_type,
                        media_ref=f"demo-{doc_type}-verificado",
                        verified=True,
                    )
                )

        db.commit()
    print(f"Seed logístico listo: {created_partners} paqueterías aliadas nuevas + repartidor demo (59179990001).")


if __name__ == "__main__":
    seed_logistics()
