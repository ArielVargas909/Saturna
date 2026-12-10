"""Créditos prepagados del vendedor (modo de cobro "prepago").

Por qué existe: con la comisión cobrada en efectivo por el repartidor, Saturna dependía de que cada repartidor
le devolviera la comisión (deuda, liquidaciones, pérdidas) y además custodiaba el dinero que entraba por QR.
Con el prepago el vendedor paga a Saturna ANTES del recojo (QR bancario) y el repartidor cobra solo su tarifa.

1 crédito = 1 paquete. Un envío inmediato consume además IMMEDIATE_DELIVERY_CREDITS.
"""
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import to_local
from app.modules.logistics.models import Seller, SellerCreditEntry
from app.modules.notifications import whatsapp


def prepaid_mode() -> bool:
    return get_settings().billing_mode == "prepago"


def packs() -> list[dict]:
    """Paquetes de créditos a la venta, p. ej. [{"creditos": 20, "precio_bs": 50.0, "por_paquete_bs": 2.5}]."""
    out: list[dict] = []
    for chunk in (get_settings().credit_packs or "").split(","):
        if ":" not in chunk:
            continue
        qty_raw, price_raw = chunk.split(":", 1)
        try:
            qty, price = int(qty_raw.strip()), float(price_raw.strip())
        except ValueError:
            continue
        if qty > 0 and price > 0:
            out.append({"creditos": qty, "precio_bs": price, "por_paquete_bs": round(price / qty, 2)})
    return out


def packs_text() -> str:
    return ", ".join(f"{p['creditos']} envíos Bs {p['precio_bs']:.0f}" for p in packs())


def balance(db: Session, seller_id: int) -> int:
    total = db.scalar(select(func.coalesce(func.sum(SellerCreditEntry.delta), 0)).where(SellerCreditEntry.seller_id == seller_id))
    return int(total or 0)


def ensure_welcome(db: Session, seller: Seller) -> None:
    """Regala los créditos de bienvenida una sola vez (también a vendedores que ya existían)."""
    n = int(get_settings().welcome_credits or 0)
    if n <= 0:
        return
    has_any = db.scalar(select(SellerCreditEntry.id).where(SellerCreditEntry.seller_id == seller.id).limit(1))
    if has_any is None:
        db.add(SellerCreditEntry(seller_id=seller.id, delta=n, reason="bienvenida", note="Prueba gratis"))
        db.flush()


def credits_needed(num_packages: int, immediate: bool) -> int:
    extra = int(get_settings().immediate_delivery_credits or 0) if immediate else 0
    return max(1, int(num_packages or 1)) + extra


def insufficient_message(have: int, need: int) -> str:
    s = get_settings()
    qr = " Paga con el QR de Saturna y envíanos el comprobante por aquí." if s.payment_qr_url else ""
    return (
        f"Te faltan créditos: este pedido usa {need} y tienes {have}. 1 crédito = 1 paquete "
        f"(Bs {s.credit_price_bs:.2f}). Paquetes: {packs_text()}.{qr} Escribe CRÉDITOS para ver cómo recargar."
    )


def consume(db: Session, seller: Seller, need: int, order_code: str) -> None:
    ensure_welcome(db, seller)
    have = balance(db, seller.id)
    if have < need:
        raise HTTPException(402, insufficient_message(have, need))
    price = Decimal(str(get_settings().credit_price_bs))
    db.add(
        SellerCreditEntry(
            seller_id=seller.id, delta=-need, amount_bs=price * need, reason="consumo", order_code=order_code
        )
    )


def refund(db: Session, seller_id: int | None, credits: int, order_code: str) -> None:
    if not seller_id or credits <= 0:
        return
    already = db.scalar(
        select(SellerCreditEntry.id).where(
            SellerCreditEntry.seller_id == seller_id,
            SellerCreditEntry.order_code == order_code,
            SellerCreditEntry.reason == "devolucion",
        )
    )
    if already is None:
        db.add(SellerCreditEntry(seller_id=seller_id, delta=credits, reason="devolucion", order_code=order_code))


def grant_purchase(db: Session, seller_id: int, credits: int, amount_bs: Decimal, note: str = "") -> dict:
    """El superadmin registra una compra de créditos ya pagada por QR (o un ajuste)."""
    seller = db.get(Seller, seller_id)
    if seller is None:
        raise HTTPException(404, "Vendedor no encontrado")
    if credits == 0:
        raise HTTPException(422, "La cantidad de créditos no puede ser cero")
    ensure_welcome(db, seller)
    db.add(
        SellerCreditEntry(
            seller_id=seller.id,
            delta=credits,
            amount_bs=amount_bs,
            reason="compra" if credits > 0 and amount_bs > 0 else "ajuste",
            note=note[:200],
        )
    )
    db.commit()
    bal = balance(db, seller.id)
    if credits > 0:
        whatsapp.send_text(
            seller.phone,
            f"¡Recarga confirmada! Sumamos {credits} crédito(s) a tu cuenta Saturna. Tienes {bal} envío(s) disponibles.",
        )
    return {"ok": True, "vendedor": seller.name, "telefono": seller.phone, "creditos": bal}


def seller_summary(db: Session, seller: Seller) -> dict:
    ensure_welcome(db, seller)
    s = get_settings()
    return {
        "creditos_disponibles": balance(db, seller.id),
        "precio_por_paquete_bs": s.credit_price_bs,
        "paquetes_a_la_venta": packs(),
        "qr_de_pago": s.payment_qr_url or "",
        "como_recargar": (
            "Paga el paquete que quieras con el QR de Saturna y manda el comprobante por este chat; "
            "cargamos tus créditos apenas lo verifiquemos."
        ),
    }


def all_balances(db: Session) -> list[dict]:
    rows = db.execute(
        select(
            Seller.id,
            Seller.name,
            Seller.phone,
            func.coalesce(func.sum(SellerCreditEntry.delta), 0),
            func.coalesce(
                func.sum(SellerCreditEntry.amount_bs).filter(SellerCreditEntry.reason == "compra"), 0
            ),
        )
        .join(SellerCreditEntry, SellerCreditEntry.seller_id == Seller.id, isouter=True)
        .group_by(Seller.id, Seller.name, Seller.phone)
        .order_by(Seller.name)
    ).all()
    entries = db.scalars(select(SellerCreditEntry).order_by(SellerCreditEntry.id.desc())).all()
    by_seller: dict[int, list[SellerCreditEntry]] = {}
    for e in entries:
        by_seller.setdefault(e.seller_id, []).append(e)

    def _detail(sid: int) -> dict:
        es = by_seller.get(sid, [])
        used = sum(-e.delta for e in es if e.reason == "consumo") - sum(e.delta for e in es if e.reason == "devolucion")
        return {
            "regalo": sum(e.delta for e in es if e.reason == "bienvenida"),
            "comprados": sum(e.delta for e in es if e.reason == "compra"),
            "usados": used,
            "movimientos": [
                {
                    "fecha": to_local(e.created_at).strftime("%d/%m %H:%M"),
                    "motivo": e.reason,
                    "creditos": e.delta,
                    "pedido": e.order_code,
                }
                for e in es[:8]
            ],
        }

    return [
        {
            "seller_id": sid,
            "nombre": name,
            "telefono": phone,
            "creditos": int(bal or 0),
            "comprado_bs": float(paid or 0),
            **_detail(sid),
        }
        for sid, name, phone, bal, paid in rows
    ]
