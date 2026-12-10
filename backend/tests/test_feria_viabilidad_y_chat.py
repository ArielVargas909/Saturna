"""Pruebas de las correcciones para la feria: chatbot de vendedores (listas de clientes, audios),
cupos de IA de la plataforma, QR de ingreso solo para la paquetería de destino y modelo económico."""
import base64
import hashlib
import hmac
import json

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models import Package
from app.modules.ai_agent import audio as audio_svc
from app.modules.ai_agent import service as agent_svc
from app.modules.ai_agent import state_machine
from app.modules.logistics import economics, intake_qr
from app.modules.logistics.models import Pickup, PickupItem, PickupRequest
from app.modules.logistics.superadmin_auth import create_superadmin_account, create_superadmin_token
from app.modules.notifications import whatsapp
from app.modules.tenants import service as tenants_svc
from tests.conftest import make_tenant

LISTA = (
    "Quiero que recojan en Calle Comercio 123, Centro. Clientes: Juan Perez 71234567 polera talla M; "
    "Maria Lopez 72223333 zapatos 2kg; Carlos 73334444 audifonos. Enviar a Paqueteria Sol"
)


def _offline(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "llm_api_key", "")
    monkeypatch.setattr(s, "gemini_api_key", "")


def test_phone_is_never_taken_as_quantity():
    data, _ = state_machine.extract_pickup_fields("Juan 71234567 polera", "inicio_recojo", {})
    assert data.get("num_articulos", 1) == 1
    data, _ = state_machine.extract_pickup_fields("son 3 paquetes", "inicio_recojo", {})
    assert data["num_articulos"] == 3


def test_extract_recipients_from_free_text_and_lists():
    r = state_machine.extract_recipients(LISTA)
    assert [x["comprador_nombre"] for x in r] == ["Juan Perez", "Maria Lopez", "Carlos"]
    assert [x["comprador_telefono"] for x in r] == ["59171234567", "59172223333", "59173334444"]
    assert r[1]["peso_kg"] == 2.0 and r[0]["contenido"] == "polera talla M"
    r2 = state_machine.extract_recipients("1. Juan 71234567 - polera\n2. Ana 72223333 - zapatos 1.5 kg")
    assert [x["comprador_nombre"] for x in r2] == ["Juan", "Ana"]
    r3 = state_machine.extract_recipients("Juan 71234567 polera, Ana Gomez 72223333 zapatos, Luis 73334444 gorra")
    assert [x["contenido"] for x in r3] == ["polera", "zapatos", "gorra"]


def test_seller_list_creates_one_pickup_with_all_recipients_and_sane_price(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)  # Paquetería Sol
    make_tenant(client, name="Paquetería Luna", email="b@luna.com")
    with SessionLocal() as db:
        agent_svc.handle_message(db, "59170009999", "Hola, quiero enviar 3 paquetes")
        agent_svc.handle_message(db, "59170009999", LISTA)
        quote = agent_svc.handle_message(db, "59170009999", "desde mi casa")
        assert "Bs 17.00" in quote["reply"] and "3 paquetes" in quote["reply"]
        done = agent_svc.handle_message(db, "59170009999", "confirmo")
        assert "Paquetería Sol" in done["reply"]
        req = db.scalars(select(PickupRequest)).one()
        items = db.scalars(select(PickupItem).where(PickupItem.request_id == req.id)).all()
        assert len(items) == 3 and float(req.total_bs) == 17.0
        assert req.destination_center_name == "Paquetería Sol"


def test_absurd_quantities_are_rejected(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    with SessionLocal() as db:
        agent_svc.handle_message(db, "59170008888", "quiero enviar 80 paquetes desde mi casa en Sopocachi, Av Ecuador 1")
        r = agent_svc.handle_message(db, "59170008888", "pesan 20 kg, para Ana 71234567")
        assert "más de 50 paquetes" in r["reply"]
        assert db.scalars(select(PickupRequest)).first() is None


def test_seller_messages_do_not_consume_package_center_plan(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)  # plan gratuito: 10 consultas IA/mes
    with SessionLocal() as db:
        for i in range(15):
            r = agent_svc.handle_message(db, f"5917000{3000 + i}", "Hola, quiero cotizar recojo a domicilio")
            assert r["limit_reached"] is False
        tenant_id = r["tenant_id"]
        assert tenants_svc.get_counter(db, tenant_id).ai_queries == 0


def test_platform_ai_cap_protects_costs(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    monkeypatch.setattr(get_settings(), "platform_ai_monthly_limit", 2)
    with SessionLocal() as db:
        for i in range(2):
            agent_svc.handle_message(db, f"5917000{4000 + i}", "Hola, quiero cotizar recojo a domicilio")
        r = agent_svc.handle_message(db, "59170004999", "Hola, quiero cotizar recojo a domicilio")
        assert r["limit_reached"] is True and "asesor" in r["reply"]


def _active_courier_headers(client, phone="59176660009"):
    from app.modules.logistics.models import Courier

    rc = client.post("/logistics/couriers/register", json={
        "phone": phone, "name": "Rita Mamani", "vehicle_type": "moto",
        "zones": ["Centro"], "accepted_liability": True})
    with SessionLocal() as db:
        db.get(Courier, rc.json()["id"]).status = "activo"
        db.commit()
    code = client.post("/courier-portal/auth/request-code", json={"phone": phone}).json()["demo_code"]
    tok = client.post("/courier-portal/auth/verify-code", json={"phone": phone, "code": code}).json()["access_token"]
    return rc.json()["id"], {"Authorization": f"Bearer {tok}"}


def test_intake_qr_only_for_destination_center(client, monkeypatch):
    from app.modules.logistics import service as log_svc

    _offline(monkeypatch)
    h_sol = make_tenant(client)
    h_luna = make_tenant(client, name="Paquetería Luna", email="b@luna.com")
    cid, h_courier = _active_courier_headers(client)
    with SessionLocal() as db:
        for m in ("Hola, quiero enviar 3 paquetes", LISTA, "desde mi casa", "confirmo"):
            agent_svc.handle_message(db, "59170007777", m)
        pickup = db.scalars(select(Pickup)).one()
        log_svc.assign_pickup_courier(db, pickup.id, cid)
    luna_qr = client.post("/partner-ops/intake-qr/issue", headers=h_luna, json={}).json()["token"]
    wrong = client.post("/courier-portal/scan", headers=h_courier, json={"token": luna_qr})
    assert wrong.status_code == 403 and "Paquetería Sol" in wrong.json()["detail"]
    sol_qr = client.post("/partner-ops/intake-qr/issue", headers=h_sol, json={}).json()["token"]
    ok = client.post("/courier-portal/scan", headers=h_courier, json={"token": sol_qr})
    assert ok.status_code == 200, ok.text
    with SessionLocal() as db:
        assert len(db.scalars(select(Package)).all()) == 3


def _post_webhook(client, payload):
    s = get_settings()
    s.whatsapp_app_secret = "secreto"
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(b"secreto", body, hashlib.sha256).hexdigest()
    return client.post("/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": sig})


def test_voice_note_without_transcription_asks_for_text(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    whatsapp.SENT_LOG.clear()
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"id": "wamid-audio-1", "from": "59170006666", "type": "audio", "audio": {"id": "media-1"}}]}}]}]}
    assert _post_webhook(client, payload).status_code == 200
    assert any(m["type"] == "text" and "audio" in m["text"] for m in whatsapp.SENT_LOG)


def test_voice_note_is_transcribed_and_handled_as_text(client, monkeypatch):
    _offline(monkeypatch)
    make_tenant(client)
    whatsapp.SENT_LOG.clear()
    monkeypatch.setattr(whatsapp, "download_media", lambda media_id: (b"OggS-fake", "audio/ogg"))
    monkeypatch.setattr(audio_svc, "transcribe", lambda data, mime: "Hola, quiero cotizar recojo a domicilio")
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"id": "wamid-audio-2", "from": "59170005555", "type": "audio", "audio": {"id": "media-2"}}]}}]}]}
    assert _post_webhook(client, payload).status_code == 200
    assert any(m["type"] == "text" and "dirección" in m["text"] for m in whatsapp.SENT_LOG)


def test_simulate_audio_endpoint(client, monkeypatch):
    _offline(monkeypatch)
    headers = make_tenant(client)
    audio_b64 = base64.b64encode(b"fake-webm-audio").decode()
    r = client.post("/agent/simulate-audio", headers=headers, json={"phone": "70005555", "audio_base64": audio_b64})
    assert r.status_code == 503  # sin clave de Gemini se informa claramente
    monkeypatch.setattr(audio_svc, "can_transcribe", lambda: True)
    monkeypatch.setattr(audio_svc, "transcribe", lambda data, mime: "quiero cotizar recojo a domicilio")
    r = client.post("/agent/simulate-audio", headers=headers, json={"phone": "70005555", "audio_base64": audio_b64})
    assert r.status_code == 200 and r.json()["transcripcion"].startswith("quiero")


def test_economics_model_and_endpoint(client):
    sim = economics.simulate(pickups_per_month=300, packages_per_pickup=2, delivery_share=0.3,
                             basic_subscriptions=0, premium_subscriptions=0, billing_mode="comision")
    m = sim["mensual"]
    assert m["ingreso_comisiones_bs"] == 300 * 3 + 180 * 3
    assert m["utilidad_bs"] == round(
        m["ingreso_comisiones_bs"] - m["impuestos_bs"] - m["costo_variable_bs"] - m["costo_fijo_bs"], 2
    )
    assert sim["por_pedido"]["margen_recojo_bs"] > 0 and sim["punto_equilibrio_sin_suscripciones"] > 0
    # El prepago deja más por recojo que la comisión cobrada en efectivo (sin pérdidas de cobranza)
    comp = {c["modo"]: c for c in sim["comparacion_modelos"]}
    assert comp["prepago"]["contribucion_por_recojo_bs"] > comp["comision"]["contribucion_por_recojo_bs"]
    assert comp["prepago"]["punto_equilibrio_recojos_mes"] < comp["comision"]["punto_equilibrio_recojos_mes"]
    # WhatsApp cobra las respuestas del bot desde oct-2026: el costo por recojo ya no es despreciable
    assert sim["por_pedido"]["whatsapp_bs"] > 1
    with SessionLocal() as db:
        admin = create_superadmin_account(db, email="eco@saturna.com", name="Eco", password="SuperPassword2026!")
        token = create_superadmin_token(admin.id)
    assert client.get("/superadmin/economics").status_code in (401, 403)
    r = client.get("/superadmin/economics?recojos_mes=100&costo_equipo_bs=2750",
                   headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and "mes_actual" in r.json()
    assert r.json()["proyeccion"]["mensual"]["costo_fijo_bs"] == get_settings().cost_fixed_monthly_bs + 2750


def test_commission_is_configurable(monkeypatch):
    from app.modules.logistics import pricing
    monkeypatch.setattr(get_settings(), "commission_pickup_bs", 4.5)
    assert pricing.quote_pickup(zone="Centro")["desglose_bs"]["comision_plataforma"] == 4.5


def test_courier_gets_portal_link_when_assigned_and_when_asking(client, monkeypatch):
    from app.modules.logistics import service as log_svc
    from app.modules.logistics.models import Courier

    _offline(monkeypatch)
    make_tenant(client)
    monkeypatch.setattr(get_settings(), "courier_form_url", "https://saturna.example/#/postular-repartidor")
    monkeypatch.setattr(get_settings(), "courier_portal_url", "")
    rc = client.post("/logistics/couriers/register", json={
        "phone": "59176660001", "name": "Pedro Copa", "vehicle_type": "moto",
        "zones": ["Centro"], "accepted_liability": True})
    with SessionLocal() as db:
        courier = db.get(Courier, rc.json()["id"])
        courier.status = "activo"
        db.commit()
        _, pickup, _ = log_svc.create_pickup_order(
            db, seller_phone="59170001234", seller_name="Vendedora", seller_type="domicilio_particular",
            pickup_address="Av. Ecuador 1", pickup_zone="Sopocachi", buyer_name="Ana", buyer_phone="71234567")
        whatsapp.SENT_LOG.clear()
        log_svc.assign_pickup_courier(db, pickup.id, courier.id)
        link = "https://saturna.example/r/portal/?tel=76660001"
        assert any(m["type"] == "text" and link in m["text"] for m in whatsapp.SENT_LOG)
        r = agent_svc.handle_message(db, "59176660001", "hola, qué pedidos tengo?")
        assert r["role"] == "courier" and link in r["reply"]


def test_intake_qr_scanned_in_pickup_scanner_gets_clear_message(client, monkeypatch):
    _offline(monkeypatch)
    h_sol = make_tenant(client)
    with SessionLocal() as db:
        for m in ("Hola, quiero enviar 3 paquetes", LISTA, "desde mi casa", "confirmo"):
            agent_svc.handle_message(db, "59170006767", m)
        token, _ = intake_qr.issue_intake_qr(db, db.scalars(select(Pickup)).one().id)
    r = client.post("/qr/validate", headers=h_sol, json={"token": token})
    assert r.status_code == 422 and "lo escanea el repartidor" in r.json()["detail"]
