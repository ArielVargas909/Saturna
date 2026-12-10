"""Modelo de cobro prepago, toma de pedidos por el repartidor, pedidos programados y controles antifraude."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.timeutil import to_local, utcnow
from app.db.session import SessionLocal
from app.modules.logistics import credits
from app.modules.logistics import service as log_svc
from app.modules.logistics.models import LogisticsIncident, Seller
from app.modules.notifications import whatsapp
from tests.test_rbac_intake_qr_reports import (
    _active_courier,
    _courier_headers,
    _login_superadmin_with_2fa,
    _register_partner_owner,
)


@pytest.fixture
def prepago(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "billing_mode", "prepago")
    monkeypatch.setattr(s, "welcome_credits", 10)
    monkeypatch.setattr(s, "offer_notify_couriers", 2)
    return s


def _pickup(client, headers, seller="59174440001", center="Paquetería Sopocachi", n_buyers=2, **extra):
    items = [
        {"buyer_name": f"Cliente {i}", "buyer_phone": f"7111000{i}", "declared_content": "Polera"}
        for i in range(n_buyers)
    ]
    body = {
        "seller_phone": seller,
        "seller_name": "Tienda Prueba",
        "seller_type": "domicilio_particular",
        "pickup_address": "Calle 1",
        "zone": "Sopocachi",
        "destination_center_name": center,
        "items": items,
        **extra,
    }
    return client.post("/logistics/pickups", headers=headers, json=body)


def test_prepago_credits_courier_keeps_cash_and_no_debt(client, prepago):
    owner = _register_partner_owner(client, email="sopo@saturna.com", name="Paquetería Sopocachi")
    sup = _login_superadmin_with_2fa(client)
    cid = _active_courier(client, sup, "59177771111", "Ana Moto")

    rp = _pickup(client, owner)
    assert rp.status_code == 201, rp.text
    # Bs 12 base + Bs 1 por el segundo paquete; SIN comisión dentro del total: se pagó con 2 créditos
    assert rp.json()["total_bs"] == 13.0
    with SessionLocal() as db:
        seller = db.scalar(select(Seller).where(Seller.phone == "59174440001"))
        assert credits.balance(db, seller.id) == 8
        seller_id = seller.id

    # El repartidor lo toma desde su portal y cobra en efectivo: se queda todo, no le debe nada a Saturna
    ch = _courier_headers(client, "59177771111")
    offers = client.get("/courier-portal/offers", headers=ch).json()
    assert [o["codigo"] for o in offers["disponibles"]] == [rp.json()["code"]]
    assert "contacto_telefono" not in offers["disponibles"][0]  # sin datos personales antes de tomarlo
    whatsapp.SENT_LOG.clear()
    took = client.post(f"/courier-portal/offers/recojo/{rp.json()['pickup_id']}/take", headers=ch)
    assert took.status_code == 200, took.text
    seller_qr = [m for m in whatsapp.SENT_LOG if m.get("type") == "image" and m.get("to") == "59174440001"][0]
    token = seller_qr["caption"].split("Código: ")[1].strip()
    assert client.post("/courier-portal/scan", headers=ch, json={"token": token, "metodo_pago": "efectivo"}).status_code == 200
    dash = client.get("/courier-portal/dashboard", headers=ch).json()
    assert dash["saldo"]["deuda_bs"] == 0

    # Sin créditos no hay pedido (402) y el mensaje explica cómo recargar
    with SessionLocal() as db:
        db.add(credits.SellerCreditEntry(seller_id=seller_id, delta=-8, reason="ajuste"))
        db.commit()
    r = _pickup(client, owner, n_buyers=1)
    assert r.status_code == 402 and "créditos" in r.json()["detail"]

    # El superadmin registra la compra pagada por QR y el vendedor recibe aviso
    ok = client.post(f"/superadmin/sellers/{seller_id}/credits", headers=sup, json={"creditos": 20, "monto_bs": 50})
    assert ok.status_code == 200 and ok.json()["creditos"] == 20
    lst = client.get("/superadmin/seller-credits", headers=sup).json()
    assert lst["vendedores"][0]["comprado_bs"] == 50.0
    assert cid


def test_first_courier_to_accept_wins_and_limits(client, prepago, monkeypatch):
    owner = _register_partner_owner(client, email="sopo2@saturna.com", name="Paquetería Sopocachi")
    sup = _login_superadmin_with_2fa(client)
    _active_courier(client, sup, "59177772221", "Primero")
    _active_courier(client, sup, "59177772222", "Segundo")
    whatsapp.SENT_LOG.clear()
    rp = _pickup(client, owner, n_buyers=1)
    pid = rp.json()["pickup_id"]
    # Se avisa a 2 repartidores (OFFER_NOTIFY_COURIERS) con el enlace para tomarlo
    avisos = [m for m in whatsapp.SENT_LOG if "Pedido disponible" in m.get("text", "")]
    assert len(avisos) == 2

    h1, h2 = _courier_headers(client, "59177772221"), _courier_headers(client, "59177772222")
    assert client.post(f"/courier-portal/offers/recojo/{pid}/take", headers=h1).status_code == 200
    second = client.post(f"/courier-portal/offers/recojo/{pid}/take", headers=h2)
    assert second.status_code == 409 and "Otro repartidor" in second.json()["detail"]

    # Nadie acapara pedidos: máximo COURIER_MAX_ACTIVE_ORDERS a la vez
    monkeypatch.setattr(get_settings(), "courier_max_active_orders", 1)
    rp2 = _pickup(client, owner, seller="59174440009", n_buyers=1)
    blocked = client.post(f"/courier-portal/offers/recojo/{rp2.json()['pickup_id']}/take", headers=h1)
    assert blocked.status_code == 409
    # La central puede seguir asignando a mano como respaldo
    with SessionLocal() as db:
        assert log_svc.get_order_status(db, code=rp.json()["code"])["repartidor"] == "Primero"


def test_scheduled_pickup_visible_to_couriers_only_near_the_time_and_to_the_center(client, prepago):
    owner = _register_partner_owner(client, email="sopo3@saturna.com", name="Paquetería Sopocachi")
    sup = _login_superadmin_with_2fa(client)
    _active_courier(client, sup, "59177773331", "Carlos")
    when_local = to_local(utcnow() + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    rp = _pickup(client, owner, n_buyers=1, scheduled_at_local=when_local.strftime("%Y-%m-%d %H:%M"))
    assert rp.status_code == 201, rp.text
    ch = _courier_headers(client, "59177773331")
    offers = client.get("/courier-portal/offers", headers=ch).json()
    assert offers["disponibles"] == [] and offers["programados_proximos"][0]["programado_para"].endswith("10:00")
    early = client.post(f"/courier-portal/offers/recojo/{rp.json()['pickup_id']}/take", headers=ch)
    assert early.status_code == 409

    ov = client.get("/partner-ops/overview", headers=owner).json()
    inc = ov["recojos_entrantes"][0]
    assert inc["programado_para"].endswith("10:00")
    assert inc["verificacion"]["vendedor"]["nivel"] == "nuevo"
    assert "QR de ingreso" in inc["verificacion"]["como_se_confirma"]

    # Una fecha pasada o demasiado lejana se rechaza
    past = to_local(utcnow() - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
    assert _pickup(client, owner, n_buyers=1, scheduled_at_local=past).status_code == 422


def test_new_seller_open_order_limit(client, prepago, monkeypatch):
    owner = _register_partner_owner(client, email="sopo4@saturna.com", name="Paquetería Sopocachi")
    monkeypatch.setattr(get_settings(), "new_seller_max_open_orders", 2)
    assert _pickup(client, owner, n_buyers=1).status_code == 201
    assert _pickup(client, owner, n_buyers=1).status_code == 201
    third = _pickup(client, owner, n_buyers=1)
    assert third.status_code == 429 and "nuevo" in third.json()["detail"]


def test_otp_locks_after_five_failures(client):
    sup = _login_superadmin_with_2fa(client)
    _active_courier(client, sup, "59177774441", "Dora")
    real = client.post("/courier-portal/auth/request-code", json={"phone": "59177774441"}).json()["demo_code"]
    wrong = "000000" if real != "000000" else "111111"
    codes = [client.post("/courier-portal/auth/verify-code", json={"phone": "59177774441", "code": wrong}).status_code
             for _ in range(5)]
    assert codes[-1] == 429
    # Ni el código correcto sirve ya: hay que pedir otro
    assert client.post("/courier-portal/auth/verify-code", json={"phone": "59177774441", "code": real}).status_code == 401


def test_scan_far_from_pickup_point_logs_incident(client, prepago):
    owner = _register_partner_owner(client, email="sopo5@saturna.com", name="Paquetería Sopocachi")
    sup = _login_superadmin_with_2fa(client)
    _active_courier(client, sup, "59177775551", "Eva")
    with SessionLocal() as db:
        req, pickup, _ = log_svc.create_pickup_order(
            db, seller_phone="59174445555", seller_name="Tienda GPS", seller_type="domicilio_particular",
            pickup_address="GPS", pickup_zone="Sopocachi", destination_center_name="Paquetería Sopocachi",
            items=[{"buyer_name": "Leo", "buyer_phone": "71112222", "declared_content": "Libro"}],
            pickup_lat=-16.5100, pickup_lng=-68.1270,
        )
        pid = pickup.id
    ch = _courier_headers(client, "59177775551")
    whatsapp.SENT_LOG.clear()
    client.post(f"/courier-portal/offers/recojo/{pid}/take", headers=ch)
    img = [m for m in whatsapp.SENT_LOG if m.get("type") == "image" and m.get("to") == "59174445555"][0]
    token = img["caption"].split("Código: ")[1].strip()
    # Escanea en El Alto (~8 km): no se bloquea (el GPS puede fallar) pero queda registrado para revisión
    r = client.post("/courier-portal/scan", headers=ch,
                    json={"token": token, "metodo_pago": "efectivo", "lat": -16.5050, "lng": -68.1990})
    assert r.status_code == 200 and "km" in r.json()["alerta_ubicacion"]
    with SessionLocal() as db:
        assert db.scalar(select(LogisticsIncident).where(LogisticsIncident.incident_type == "ubicacion_sospechosa"))
    assert owner


def test_immediate_rejected_by_buyer_refunds_credits(client, prepago):
    with SessionLocal() as db:
        req, pickup, _ = log_svc.create_pickup_order(
            db, seller_phone="59174446666", seller_name="Tienda Rápida", seller_type="domicilio_particular",
            pickup_address="GPS", pickup_zone="Centro", service_mode="inmediato",
            items=[{"buyer_name": "Mia", "buyer_phone": "71113333", "declared_content": "Torta"}],
            pickup_lat=-16.50, pickup_lng=-68.13, dest_lat=-16.52, dest_lng=-68.11,
        )
        assert req.service_credits == 2  # 1 paquete + 1 por entrega inmediata
        assert credits.balance(db, req.seller_id) == 8
        log_svc.buyer_answer_immediate(db, pickup, accepted=False)
        assert credits.balance(db, req.seller_id) == 10


def test_backup_pin_locks_after_five_wrong_attempts(client):
    from app.modules.logistics import qr_delivery

    owner = _register_partner_owner(client, email="pin@saturna.com", name="Paquetería PIN")
    sup = _login_superadmin_with_2fa(client)
    cid = _active_courier(client, sup, "59177776661", "Fede")
    pkg = client.post("/packages", headers=owner, json={"buyer_phone": "72225555", "buyer_name": "Rosa", "sender": "X"}).json()
    d = client.post("/logistics/deliveries", headers=owner, json={
        "package_id": pkg["id"], "buyer_phone": "72225555", "delivery_address": "Av. Arce", "zone": "Centro",
        "vehicle_type": "moto", "is_night": False}).json()
    client.post(f"/superadmin/deliveries/{d['delivery_id']}/assign", headers=sup, json={"courier_id": cid})
    with SessionLocal() as db:
        pin = qr_delivery.generate_backup_pin(db, delivery_id=d["delivery_id"])["pin"]
    ch = _courier_headers(client, "59177776661")
    wrong = "123456" if pin != "123456" else "654321"
    for _ in range(5):
        client.post("/courier-portal/deliveries/validate-pin", headers=ch, json={"delivery_id": d["delivery_id"], "pin": wrong})
    late = client.post("/courier-portal/deliveries/validate-pin", headers=ch, json={"delivery_id": d["delivery_id"], "pin": pin})
    assert late.status_code == 409 and "expiró" in late.json()["detail"]


def test_full_price_summary_shows_total_breakdown_for_seller_and_buyer(prepago):
    from app.modules.logistics import pricing

    paq = pricing.full_price_summary(pickup_bs=13.0, num_items=2, credits_left=8)
    # recojo 13 + 2 créditos (Bs 5) + entrega opcional 12 por paquete = 42 → 21 por paquete
    assert paq["servicio_saturna_bs"] == 5.0
    assert paq["paga_vendedor_bs"] == 18.0
    assert paq["total_envio_completo_bs"] == 42.0
    assert paq["por_paquete_bs"] == 21.0
    assert "te quedan 8" in paq["texto_vendedor"] and "Bs 21.00 por paquete" in paq["texto_vendedor"]

    inm = pricing.full_price_summary(pickup_bs=12.0, immediate=True, delivery_bs=15.0, seller_name="Tienda")
    # 1 paquete + 1 crédito extra por envío inmediato = 2 créditos (Bs 5)
    assert inm["creditos_que_usa"] == 2
    assert inm["total_envio_completo_bs"] == 32.0
    assert "Bs 32.00" in inm["texto_cliente"] and "Bs 15.00" in inm["texto_cliente"]


def test_report_shows_prepaid_income(client, prepago):
    sup = _login_superadmin_with_2fa(client)
    owner = _register_partner_owner(client, email="rep@saturna.com", name="Paquetería Sopocachi")
    assert _pickup(client, owner, seller="59174449999").status_code == 201
    with SessionLocal() as db:
        seller = db.scalar(select(Seller).where(Seller.phone == "59174449999"))
        credits.grant_purchase(db, seller.id, 20, __import__("decimal").Decimal("50"))
    r = client.get("/superadmin/reports?period=diario", headers=sup)
    assert r.status_code == 200, r.text
    res = r.json()["resumen"]
    assert res["modo_cobro"] == "prepago"
    assert res["creditos_vendidos_bs"] == 50.0
    assert res["creditos_usados"] == 2
    assert res["ingresos_saturna_bs"] >= 50.0
    ov = client.get("/superadmin/overview", headers=sup).json()["summary"]
    assert ov["billing_mode"] == "prepago" and ov["credit_sales_bs"] == 50.0
    assert res["creditos_regalados"] == 10
    sc = client.get("/superadmin/seller-credits", headers=sup).json()["vendedores"]
    row = next(v for v in sc if v["telefono"] == "59174449999")
    assert (row["regalo"], row["comprados"], row["usados"], row["creditos"]) == (10, 20, 2, 28)
    assert {m["motivo"] for m in row["movimientos"]} == {"bienvenida", "consumo", "compra"}
    rm = client.get("/superadmin/revenue-model?period=diario", headers=sup).json()
    assert rm["modo_cobro"] == "prepago"
    assert rm["ingresos_total_bs"] == res["ingresos_saturna_bs"]
    assert any("Créditos" in c["concepto"] for c in rm["cobros_saturna"])
    assert rm["dinero_que_no_es_de_saturna"][0]["va_a"].startswith("Repartidor")
