"""Correcciones de la prueba real por WhatsApp: precio igual en cotización y confirmación, destino guardado,
datos mínimos al vendedor, GPS, QR que escanea siempre el repartidor y envío inmediato con confirmación del cliente."""
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.modules.ai_agent import logistics_tools as lt
from app.modules.ai_agent import service as agent_svc
from app.modules.ai_agent.tools import Ctx
from app.modules.logistics import partners as partners_svc
from app.modules.logistics import pricing
from app.modules.logistics import service as log_svc
from app.modules.logistics.models import Courier, Pickup, PickupRequest
from app.modules.logistics.schemas import PartnerCreateIn, PartnerPriceIn
from app.modules.notifications import whatsapp
from app.modules.notifications.router import location_to_text
from tests.conftest import make_tenant

SELLER = "59173725567"
GPS_SELLER = "-16.500000,-68.120000"
GPS_BUYER = "-16.530000,-68.090000"


def _offline(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "llm_api_key", "")
    monkeypatch.setattr(s, "gemini_api_key", "")


def _partner(db):
    return partners_svc.create_partner(
        db,
        PartnerCreateIn(
            name="Envíos Miraflores Sur",
            zone="Miraflores",
            prices=[PartnerPriceIn(weight_tier="1-2kg", min_price_bs=15, max_price_bs=20)],
        ),
    )


def _courier(client, phone="59179990011"):
    rc = client.post("/logistics/couriers/register", json={
        "phone": phone, "name": "Nicolas Barrios", "vehicle_type": "scooter",
        "zones": ["Miraflores"], "accepted_liability": True})
    with SessionLocal() as db:
        db.get(Courier, rc.json()["id"]).status = "activo"
        db.commit()
    code = client.post("/courier-portal/auth/request-code", json={"phone": phone}).json()["demo_code"]
    tok = client.post("/courier-portal/auth/verify-code", json={"phone": phone, "code": code}).json()["access_token"]
    return rc.json()["id"], {"Authorization": f"Bearer {tok}"}


def test_confirmed_price_equals_quote_and_destination_is_saved(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    with SessionLocal() as db:
        partner = _partner(db)
        ctx = Ctx(db=db, phone=SELLER, role="seller")
        q = lt.cotizar_recojo(ctx, tipo_vendedor="domicilio_particular", zona="Miraflores", num_articulos=2,
                              tarifa_paqueteria_bs=15)
        assert q["total_bs"] == 16.0
        r = lt.crear_pedido_recojo(
            ctx, direccion_recojo="Calle 2", zona="Miraflores", num_articulos=2,
            partner_center_id=partner.id, tarifa_paqueteria_bs=15,
            paquetes=[{"comprador_nombre": "Luis Pérez", "comprador_telefono": "73505592", "contenido": "Polera"},
                      {"comprador_nombre": "Ana Paz", "comprador_telefono": "73505593", "contenido": "Gorra"}])
        assert r["ok"] and r["total_bs"] == q["total_bs"]
        assert r["paqueteria_destino"] == "Envíos Miraflores Sur"
        # Por nombre (sin id) también se guarda la aliada
        r2 = lt.crear_pedido_recojo(
            ctx, direccion_recojo="Calle 2", zona="Miraflores", paqueteria_destino="envios miraflores sur",
            paquetes=[{"comprador_nombre": "Luis", "comprador_telefono": "73505592", "contenido": "Polera"}])
        assert r2["paqueteria_destino"] == "Envíos Miraflores Sur"


def test_destination_is_required_and_seller_only_gives_name_phone_content(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    with SessionLocal() as db:
        ctx = Ctx(db=db, phone="59170001111", role="seller")
        r = lt.crear_pedido_recojo(
            ctx, direccion_recojo="Calle 2", zona="Miraflores",
            paquetes=[{"comprador_nombre": "Luis", "comprador_telefono": "73505592", "contenido": "Polera"}])
        assert r.get("campo_faltante") == "paqueteria_destino"
        # No se exige peso para cotizar
        q = lt.cotizar_recojo(ctx, tipo_vendedor="domicilio_particular", zona="Miraflores")
        assert "error" not in q
    item_props = lt.LOGISTICS_SCHEMAS["crear_pedido_recojo"][1]["properties"]["paquetes"]["items"]["properties"]
    assert set(item_props) == {"comprador_nombre", "comprador_telefono", "contenido"}
    prompt = lt.logistics_prompt_addon("seller")
    assert "NO pidas dirección" in prompt and "cobro en destino" in prompt


def test_gps_location_from_whatsapp_is_used_for_pickup(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    text = location_to_text({"latitude": -16.5, "longitude": -68.12, "name": "Mi casa"})
    assert text.startswith("[UBICACION lat=-16.500000 lng=-68.120000]")
    assert lt.parse_latlng(text) == (-16.5, -68.12)
    with SessionLocal() as db:
        ctx = Ctx(db=db, phone=SELLER, role="seller")
        r = lt.crear_pedido_recojo(
            ctx, ubicacion_recojo=text, zona="Miraflores", paqueteria_destino="Paquetería Sol",
            paquetes=[{"comprador_nombre": "Luis", "comprador_telefono": "73505592", "contenido": "Polera"}])
        req = db.scalar(select(PickupRequest).where(PickupRequest.code == r["codigo"]))
        assert (req.pickup_lat, req.pickup_lng) == (-16.5, -68.12)


def test_courier_signup_requests_get_the_courier_form_short_link(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    monkeypatch.setattr(get_settings(), "courier_form_url", "https://saturna.example/#/postular-repartidor")
    for msg in ("Pasame el link para registrarme como repartidor", "quisiera información para ser repartidor",
                "Buenas! Quiero registrarme como repartidor, qué requisitos necesito?", "requisitos para repartidores"):
        with SessionLocal() as db:
            r = agent_svc.handle_message(db, "59170002020", msg)
        assert "https://saturna.example/r/repartidor/" in r["reply"], msg


def test_immediate_delivery_seller_and_buyer_confirm_and_qr_handover(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    cid, h_courier = _courier(client)
    with SessionLocal() as db:
        ctx = Ctx(db=db, phone=SELLER, role="seller")
        q = lt.cotizar_recojo(ctx, tipo_vendedor="domicilio_particular", modo_servicio="inmediato",
                              ubicacion_recojo=GPS_SELLER, ubicacion_cliente=GPS_BUYER)
        expected = pricing.quote_immediate_delivery(-16.5, -68.12, -16.53, -68.09)["total_bs"]
        assert q["precio_entrega_cliente_bs"] == expected and q["precio_recojo_vendedor_bs"] == q["total_bs"]
        whatsapp.SENT_LOG.clear()
        r = lt.crear_pedido_recojo(
            ctx, modo_servicio="inmediato", ubicacion_recojo=GPS_SELLER, ubicacion_cliente=GPS_BUYER,
            paquetes=[{"comprador_nombre": "Luis Pérez", "comprador_telefono": "73505592", "contenido": "Polera"}])
        assert r["ok"] and r["estado"] == "esperando_cliente"
        offer = [m for m in whatsapp.SENT_LOG if m.get("to") == "59173505592"]
        assert offer and f"Bs {expected:.2f}" in offer[0]["text"]
        pickup = db.scalar(select(Pickup).where(Pickup.id == r["pickup_id"]))
        # No se puede asignar repartidor antes de que el cliente confirme
        try:
            log_svc.assign_pickup_courier(db, pickup.id, cid)
            raise AssertionError("debió fallar")
        except Exception as exc:  # HTTPException 409
            assert "no confirmó" in str(getattr(exc, "detail", exc))
        # El cliente responde SÍ por WhatsApp
        whatsapp.SENT_LOG.clear()
        ans = agent_svc.handle_message(db, "59173505592", "Sí")
        assert "Confirmaste" in ans["reply"]
        assert any(m.get("to") == SELLER and "confirmó" in m.get("text", "") for m in whatsapp.SENT_LOG)
        db.refresh(pickup)
        assert pickup.status == "pendiente_asignacion"
        whatsapp.SENT_LOG.clear()
        log_svc.assign_pickup_courier(db, pickup.id, cid)
        seller_qr = [m for m in whatsapp.SENT_LOG if m.get("to") == SELLER and m.get("type") == "image"]
        courier_txt = [m for m in whatsapp.SENT_LOG if m.get("to") == "59179990011"][0]["text"]
        assert "maps.google.com" in courier_txt and "Ubicación del cliente" in courier_txt
        token_seller = seller_qr[0]["caption"].split("Código: ")[1].strip()
    whatsapp.SENT_LOG.clear()
    picked = client.post("/courier-portal/scan", headers=h_courier, json={"token": token_seller, "metodo_pago": "qr"})
    assert picked.status_code == 200, picked.text
    buyer_qr = [m for m in whatsapp.SENT_LOG if m.get("to") == "59173505592" and m.get("type") == "image"]
    assert buyer_qr
    token_buyer = buyer_qr[0]["caption"].split("Código: ")[1].strip()
    done = client.post("/courier-portal/scan", headers=h_courier, json={"token": token_buyer, "metodo_pago": "efectivo"})
    assert done.status_code == 200, done.text
    assert done.json()["estado"] == "entregado_al_comprador"


def test_buyer_can_reject_immediate_delivery(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    with SessionLocal() as db:
        ctx = Ctx(db=db, phone=SELLER, role="seller")
        r = lt.crear_pedido_recojo(
            ctx, modo_servicio="inmediato", ubicacion_recojo=GPS_SELLER, ubicacion_cliente=GPS_BUYER,
            paquetes=[{"comprador_nombre": "Luis", "comprador_telefono": "73505592", "contenido": "Polera"}])
        ans = agent_svc.handle_message(db, "59173505592", "No gracias")
        assert "cancelamos" in ans["reply"]
        assert db.get(Pickup, r["pickup_id"]).status == "cancelado"


def test_item_content_is_saved_even_with_other_keys():
    assert log_svc._item_content({"comprador_nombre": "Lucía", "contenido_paquete": "aretes y collar"}) == "aretes y collar"
    assert log_svc._item_content({"producto": "lámpara"}) == "lámpara"


def test_courier_must_say_how_seller_paid_and_payments_are_summarized(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    cid, h_courier = _courier(client, "59179990022")
    with SessionLocal() as db:
        ctx = Ctx(db=db, phone="59170005555", role="seller")
        r = lt.crear_pedido_recojo(
            ctx, direccion_recojo="Calle 2", zona="Miraflores", paqueteria_destino="Paquetería Sol",
            paquetes=[{"comprador_nombre": "Luis", "comprador_telefono": "73505592", "contenido": "Polera"}])
        whatsapp.SENT_LOG.clear()
        log_svc.assign_pickup_courier(db, r["pickup_id"], cid)
        cap = [m for m in whatsapp.SENT_LOG if m.get("type") == "image"][0]["caption"]
        assert f"Bs {r['total_bs']:.2f}" in cap
        token = cap.split("Código: ")[1].strip()
    no_method = client.post("/courier-portal/scan", headers=h_courier, json={"token": token})
    assert no_method.status_code == 422
    ok = client.post("/courier-portal/scan", headers=h_courier, json={"token": token, "metodo_pago": "qr"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["cobro"] == {"pagador": "vendedor", "metodo": "qr", "monto_bs": r["total_bs"]}
    dash = client.get("/courier-portal/dashboard", headers=h_courier).json()
    assert dash["cobros"]["qr_bs"] == r["total_bs"] and dash["cobros"]["efectivo_bs"] == 0


def test_courier_keeps_cash_owes_commission_and_is_blocked_over_limit(client, monkeypatch):
    from app.modules.logistics.superadmin_auth import create_superadmin_account, create_superadmin_token

    _offline(monkeypatch)
    make_tenant(client)
    monkeypatch.setattr(get_settings(), "courier_debt_limit_bs", 5.0)
    cid, h_courier = _courier(client, "59179990033")

    def pickup_and_pay(method):
        with SessionLocal() as db:
            ctx = Ctx(db=db, phone="59170006666", role="seller")
            r = lt.crear_pedido_recojo(
                ctx, direccion_recojo="Calle 2", zona="Miraflores", paqueteria_destino="Paquetería Sol",
                paquetes=[{"comprador_nombre": "Luis", "comprador_telefono": "73505592", "contenido": "Polera"}])
            whatsapp.SENT_LOG.clear()
            log_svc.assign_pickup_courier(db, r["pickup_id"], cid)
            cap = [m for m in whatsapp.SENT_LOG if m.get("type") == "image"][0]["caption"]
        tok = cap.split("Código: ")[1].strip()
        res = client.post("/courier-portal/scan", headers=h_courier, json={"token": tok, "metodo_pago": method})
        assert res.status_code == 200
        return r

    r1 = pickup_and_pay("efectivo")  # se queda con todo; debe la comisión (Bs 3)
    saldo = client.get("/courier-portal/dashboard", headers=h_courier).json()["saldo"]
    assert saldo["deuda_bs"] == 3.0 and saldo["bloqueado_por_deuda"] is False
    pickup_and_pay("efectivo")  # deuda 6 > límite 5 -> bloqueado
    with SessionLocal() as db:
        ctx = Ctx(db=db, phone="59170006666", role="seller")
        r3 = lt.crear_pedido_recojo(
            ctx, direccion_recojo="Calle 2", zona="Miraflores", paqueteria_destino="Paquetería Sol",
            paquetes=[{"comprador_nombre": "Luis", "comprador_telefono": "73505592", "contenido": "Polera"}])
        try:
            log_svc.assign_pickup_courier(db, r3["pickup_id"], cid)
            raise AssertionError("debió bloquearse por deuda")
        except Exception as exc:
            assert "debe Bs 6.00" in str(getattr(exc, "detail", exc))
    # El superadmin registra el pago de la deuda -> vuelve a recibir pedidos
    with SessionLocal() as db:
        admin = create_superadmin_account(db, email="boss2@saturna.com", name="Boss", password="SuperSecret2026!")
        h_admin = {"Authorization": f"Bearer {create_superadmin_token(admin.id)}"}
    bals = client.get("/superadmin/courier-balances", headers=h_admin).json()["repartidores"]
    assert bals[0]["deuda_bs"] == 6.0
    paid = client.post(f"/superadmin/couriers/{cid}/settlements", headers=h_admin, json={"amount_bs": 6, "method": "qr"})
    assert paid.status_code == 201 and paid.json()["deuda_bs"] == 0
    with SessionLocal() as db:
        log_svc.assign_pickup_courier(db, r3["pickup_id"], cid)
    # Cobro con QR: Saturna recibe el dinero y le debe al repartidor su parte
    qr = client.get("/courier-portal/payment-qr", headers=h_courier, params={"monto": r1["total_bs"], "concepto": "REC"})
    assert qr.json()["generico"] is True and qr.json()["imagen"].startswith("data:image/png;base64,")
