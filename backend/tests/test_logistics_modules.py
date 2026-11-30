"""Pruebas integrales de los módulos aditivos de primera milla, última milla, repartidores,
QR/PIN de entrega a domicilio, directorio curado de aliadas, comisiones y feature flags.
"""
from decimal import Decimal

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models import Package
from app.modules.ai_agent import service as agent_svc
from app.modules.ai_agent import tools as agent_tools
from app.modules.logistics import pricing
from app.modules.logistics.models import Courier, LogisticsIncident, PlatformCommission
from app.modules.qr import service as qr_svc


def _setup_owner(client):
    r = client.post(
        "/auth/register",
        json={
            "tenant_name": "Paquetería Illimani Test",
            "name": "Dueña Demo",
            "email": "logadmin@saturna.com",
            "password": "password123",
            "phone": "59170001111",
            "zone": "La Paz",
        },
    )
    assert r.status_code == 201, r.text
    token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_pickup_and_delivery_deterministic_pricing():
    # Recojo local comercial dentro del radio consolidado (Centro) -> Bs 8 base + Bs 3 comisión = Bs 11
    q_local = pricing.quote_pickup(seller_type="local_comercial", zone="Centro", extra_km=4.0, weight_kg=2.0)
    d1 = q_local["desglose_bs"]
    assert d1["tarifa_base_recojo"] == 8.0
    assert d1["recargo_distancia"] == 0.0  # dentro de radio urbano consolidado
    assert d1["recargo_peso_volumen"] == 0.0
    assert d1["recargo_lote"] == 0.0
    assert d1["comision_plataforma"] == 3.0
    assert d1["total"] == 11.0

    # Recojo domicilio particular fuera de radio (Calacoto, 4km), 6kg, 3 artículos, ventana restringida, paquetería Bs 7
    q_home = pricing.quote_pickup(
        seller_type="domicilio_particular",
        zone="Calacoto",
        extra_km=4.0,
        weight_kg=6.0,
        num_items=3,
        restricted_window=True,
        center_fee_bs=Decimal("7.00"),
    )
    d2 = q_home["desglose_bs"]
    assert d2["tarifa_base_recojo"] == 12.0
    assert d2["recargo_distancia"] == 6.0  # 4 * 1.5
    assert d2["recargo_peso_volumen"] == 3.0  # > 5 kg
    assert d2["recargo_lote"] == 2.0  # 2 artículos adicionales * Bs 1
    assert d2["recargo_ventana_horaria"] == 3.0
    assert d2["subtotal_recojo_repartidor"] == 26.0
    assert d2["tarifa_paqueteria"] == 7.0
    assert d2["comision_plataforma"] == 3.0
    assert d2["total"] == 36.0

    # Entrega a domicilio en bici, 2 km adicionales, horario nocturno (+Bs 4) + comisión Bs 3
    q_del = pricing.quote_delivery(vehicle_type="bici", zone="Sopocachi", extra_km=2.0, is_night=True)
    dd = q_del["desglose_bs"]
    assert dd["tarifa_base_entrega"] == 10.0
    assert dd["recargo_distancia"] == 4.0  # 2 * 2.0
    assert dd["recargo_nocturno"] == 4.0
    assert dd["subtotal_entrega_repartidor"] == 18.0
    assert dd["comision_plataforma"] == 3.0
    assert dd["total"] == 21.0

    # Entrega en moto de día sin km adicionales -> Bs 12 + Bs 3 comisión = Bs 15
    q_moto = pricing.quote_delivery(vehicle_type="moto", zone="Miraflores", extra_km=0.0, is_night=False)
    assert q_moto["desglose_bs"]["tarifa_base_entrega"] == 12.0
    assert q_moto["desglose_bs"]["total"] == 15.0


def test_partner_directory_curated_only_and_correos_benchmark(client):
    headers = _setup_owner(client)
    res = client.post(
        "/admin/logistics/partners",
        headers=headers,
        json={
            "name": "Aliada Sopocachi Test",
            "zone": "Sopocachi",
            "address": "Av. Ecuador 123",
            "opening_hours": "Lun-Sáb 09:00-19:00",
            "phone": "59171234567",
            "prices": [
                {"weight_tier": "1-2kg", "min_price_bs": 5, "max_price_bs": 8},
                {"weight_tier": "3-5kg", "min_price_bs": 8, "max_price_bs": 12},
                {"weight_tier": "+5kg", "min_price_bs": 12, "max_price_bs": 18},
            ],
        },
    )
    assert res.status_code == 201, res.text

    # Consulta paquete ligero (1.5kg) -> incluye referencia Correos de Bolivia Bs 5 hasta 2kg
    light = client.get("/logistics/partners", params={"zone": "Sopocachi", "weight_kg": 1.5})
    assert light.status_code == 200
    body = light.json()
    assert len(body["aliadas"]) == 1
    assert body["aliadas"][0]["precio_rango_peso"]["weight_tier"] == "1-2kg"
    assert body["referencia_comparativa"]["tarifa_ventanilla_bs"] == 5.0

    # Consulta paquetería NO aliada -> no inventa precio y devuelve aviso explícito
    unknown = client.get("/logistics/partners", params={"q": "Paquetería Fantasma XYZ", "weight_kg": 4.0})
    assert unknown.status_code == 200
    ubody = unknown.json()
    assert ubody["es_aliada_encontrada"] is False
    assert "no es una paquetería aliada" in ubody["aviso_no_aliada"]
    assert "referencia_comparativa" not in ubody  # > 2kg


def test_pickup_courier_lifecycle_privacy_and_rating_block(client):
    headers = _setup_owner(client)

    # 1. Registro de repartidor (pendiente_verificacion) con CI, REJAP y vehículo
    rc = client.post(
        "/logistics/couriers/register",
        json={
            "phone": "59176543210",
            "name": "Mateo Rojas",
            "vehicle_type": "moto",
            "zones": ["Centro", "Sopocachi"],
            "accepted_liability": True,
            "ci_media_ref": "wa-ci-1",
            "rejap_media_ref": "wa-rejap-1",
            "vehicle_media_ref": "wa-moto-1",
        },
    )
    assert rc.status_code == 201, rc.text
    courier_id = rc.json()["id"]
    assert rc.json()["status"] == "pendiente_verificacion"
    assert len(rc.json()["documents"]) == 3

    # 2. Vendedor crea pedido de recojo
    rp = client.post(
        "/logistics/pickups",
        json={
            "seller_phone": "59171112222",
            "seller_name": "Tienda TikTok Moda",
            "seller_type": "domicilio_particular",
            "pickup_address": "Calle Rosendo Gutiérrez 500",
            "zone": "Sopocachi",
            "weight_kg": 2.0,
            "num_items": 2,
            "destination_center_name": "Paquetería Illimani Test",
        },
    )
    assert rp.status_code == 201, rp.text
    pickup_id = rp.json()["pickup_id"]
    assert rp.json()["desglose_bs"]["tarifa_base_recojo"] == 12.0
    assert rp.json()["desglose_bs"]["recargo_lote"] == 1.0
    assert rp.json()["desglose_bs"]["comision_plataforma"] == 3.0

    # No se puede asignar repartidor pendiente de verificación
    r_fail = client.post(f"/admin/logistics/pickups/{pickup_id}/assign", headers=headers, json={"courier_id": courier_id})
    assert r_fail.status_code == 409

    # 3. Admin aprueba repartidor y lo asigna
    assert client.patch(f"/admin/logistics/couriers/{courier_id}", headers=headers, json={"status": "activo"}).status_code == 200
    r_assign = client.post(f"/admin/logistics/pickups/{pickup_id}/assign", headers=headers, json={"courier_id": courier_id})
    assert r_assign.status_code == 200
    assert r_assign.json()["status"] == "repartidor_asignado"

    # Mientras está activo, el repartidor ve la dirección y teléfono del vendedor y NO tiene acceso a tools de paquetería
    assert "consultar_estado_paquete" not in [t["name"] for t in agent_tools.tool_schemas("courier")]
    assert "resumen_cobros" not in [t["name"] for t in agent_tools.tool_schemas("courier")]
    with SessionLocal() as db:
        from app.modules.logistics import service as log_svc

        active_view = log_svc.get_courier_orders(db, "59176543210")
        assert active_view["recojos"][0]["direccion_recojo"] == "Calle Rosendo Gutiérrez 500"
        assert active_view["recojos"][0]["contacto_telefono"] == "59171112222"

    # 4. Evidencia foto al recoger -> estado "recogido"
    e1 = client.post(
        "/logistics/evidence",
        json={
            "order_kind": "pickup",
            "order_id": pickup_id,
            "courier_phone": "59176543210",
            "stage": "vendedor_repartidor",
            "media_ref": "wa-foto-puerta-1",
        },
    )
    assert e1.status_code == 201
    assert e1.json()["estado"] == "recogido"

    # 5. Evidencia foto al entregar en paquetería -> "entregado_en_paqueteria" + comisión Bs 3 + datos de contacto ocultos
    e2 = client.post(
        "/logistics/evidence",
        json={
            "order_kind": "pickup",
            "order_id": pickup_id,
            "courier_phone": "59176543210",
            "stage": "repartidor_paqueteria",
            "media_ref": "wa-foto-paqueteria-1",
        },
    )
    assert e2.status_code == 201
    assert e2.json()["estado"] == "entregado_en_paqueteria"

    with SessionLocal() as db:
        from app.modules.logistics import service as log_svc

        closed_view = log_svc.get_courier_orders(db, "59176543210")
        assert closed_view["recojos"][0]["direccion_recojo"] == "[oculto tras cierre]"
        assert closed_view["recojos"][0]["contacto_telefono"] == "[oculto tras cierre]"
        comm = db.scalar(select(PlatformCommission).where(PlatformCommission.order_kind == "recojo"))
        assert comm is not None and comm.commission_bs == Decimal("3.00")

    # 6. Calificación baja (< 4.0) bloquea al repartidor por 7 días
    rate = client.post(
        "/logistics/ratings",
        json={
            "order_kind": "pickup",
            "order_id": pickup_id,
            "rater_phone": "59171112222",
            "stars": 2,
            "comment": "Llegó muy tarde",
        },
    )
    assert rate.status_code == 201
    assert rate.json()["bloqueado_7_dias"] is True

    with SessionLocal() as db:
        c = db.get(Courier, courier_id)
        assert c is not None and c.blocked_until is not None


def test_delivery_qr_and_backup_pin_validation_and_incidents(client):
    headers = _setup_owner(client)

    # Crear repartidor aprobado
    rc = client.post(
        "/logistics/couriers/register",
        json={
            "phone": "59175551111",
            "name": "Luis Condori",
            "vehicle_type": "moto",
            "zones": ["Centro"],
            "accepted_liability": True,
        },
    )
    cid = rc.json()["id"]
    client.patch(f"/admin/logistics/couriers/{cid}", headers=headers, json={"status": "activo"})

    # Crear paquete en paquetería (flujo existente) y emitir QR de uso único
    pkg_res = client.post(
        "/packages",
        headers=headers,
        json={"buyer_phone": "72223333", "buyer_name": "Carla Pérez", "sender": "Tienda Sur"},
    )
    assert pkg_res.status_code == 201
    pkg_id = pkg_res.json()["id"]
    pkg_code = pkg_res.json()["code"]
    qr_res = client.post(f"/packages/{pkg_id}/qr", headers=headers)
    assert qr_res.status_code == 200
    qr_token = qr_res.json()["token"]

    # Solicitar entrega a domicilio y asignar repartidor
    del_res = client.post(
        "/logistics/deliveries",
        json={
            "package_code": pkg_code,
            "buyer_phone": "72223333",
            "delivery_address": "Av. Camacho 1200",
            "zone": "Centro",
            "vehicle_type": "moto",
            "is_night": False,
        },
    )
    assert del_res.status_code == 201
    delivery_id = del_res.json()["delivery_id"]
    client.post(f"/admin/logistics/deliveries/{delivery_id}/assign", headers=headers, json={"courier_id": cid})

    # QR inválido -> rechazo 409 + incidente registrado
    bad_qr = client.post(
        "/logistics/deliveries/validate-qr",
        json={"delivery_id": delivery_id, "courier_phone": "59175551111", "token": "token-falso-123"},
    )
    assert bad_qr.status_code == 409
    with SessionLocal() as db:
        inc = db.scalar(select(LogisticsIncident).where(LogisticsIncident.incident_type == "qr_invalido"))
        assert inc is not None

    # QR válido -> entrega registrada, QR invalidado, paquete ENTREGADO y comisión Bs 3
    ok_qr = client.post(
        "/logistics/deliveries/validate-qr",
        json={"delivery_id": delivery_id, "courier_phone": "59175551111", "token": qr_token},
    )
    assert ok_qr.status_code == 200, ok_qr.text
    assert ok_qr.json()["comision_plataforma_bs"] == 3.0
    assert ok_qr.json()["metodo_validacion"] == "qr"

    # Re-escanear el mismo QR en mostrador o por repartidor falla (ya invalidado)
    again = client.post(
        "/logistics/deliveries/validate-qr",
        json={"delivery_id": delivery_id, "courier_phone": "59175551111", "token": qr_token},
    )
    assert again.status_code == 409
    with SessionLocal() as db:
        pkg = db.get(Package, pkg_id)
        assert pkg is not None and pkg.state == "ENTREGADO"

    # Flujo de respaldo: PIN de 6 dígitos
    pkg2 = client.post(
        "/packages",
        headers=headers,
        json={"buyer_phone": "72224444", "buyer_name": "Diego Mamani", "sender": "Tienda Norte"},
    ).json()
    d2 = client.post(
        "/logistics/deliveries",
        json={
            "package_id": pkg2["id"],
            "buyer_phone": "72224444",
            "delivery_address": "Av. Arce 2100",
            "zone": "San Jorge",
            "vehicle_type": "bici",
            "is_night": False,
        },
    ).json()
    client.post(f"/admin/logistics/deliveries/{d2['delivery_id']}/assign", headers=headers, json={"courier_id": cid})

    pin_res = client.post(f"/logistics/deliveries/{d2['delivery_id']}/backup-pin", params={"buyer_phone": "72224444"})
    assert pin_res.status_code == 200
    pin = pin_res.json()["pin"]
    assert len(pin) == 6 and pin.isdigit()

    # PIN incorrecto -> rechazado + incidente
    assert (
        client.post(
            "/logistics/deliveries/validate-pin",
            json={"delivery_id": d2["delivery_id"], "courier_phone": "59175551111", "pin": "000000"},
        ).status_code
        == 409
    )

    # PIN correcto -> entrega completada + invalidado tras uso
    ok_pin = client.post(
        "/logistics/deliveries/validate-pin",
        json={"delivery_id": d2["delivery_id"], "courier_phone": "59175551111", "pin": pin},
    )
    assert ok_pin.status_code == 200
    assert ok_pin.json()["metodo_validacion"] == "pin"
    assert (
        client.post(
            "/logistics/deliveries/validate-pin",
            json={"delivery_id": d2["delivery_id"], "courier_phone": "59175551111", "pin": pin},
        ).status_code
        == 409
    )


def test_demo_60s_and_feature_flags_toggle(client, monkeypatch):
    headers = _setup_owner(client)
    demo = client.post("/admin/logistics/demo-60s", headers=headers)
    assert demo.status_code == 200, demo.text
    body = demo.json()
    assert body["ok"] is True
    assert len(body["pasos"]) == 6
    assert body["validacion_qr"]["ok"] is True
    assert body["validacion_qr"]["comision_plataforma_bs"] == 3.0

    # Verificar que el overview admin reporta la comisión y entrega
    ov = client.get("/admin/logistics/overview", headers=headers)
    assert ov.status_code == 200
    assert ov.json()["summary"]["deliveries_total"] >= 1
    assert ov.json()["summary"]["total_commission_bs"] >= 3.0

    # Al apagar feature flags, endpoints logísticos devuelven 404 y el flujo base sigue intacto
    s = get_settings()
    monkeypatch.setattr(s, "feature_first_mile_pickup", False)
    monkeypatch.setattr(s, "feature_last_mile_delivery", False)
    monkeypatch.setattr(s, "feature_couriers", False)
    monkeypatch.setattr(s, "feature_partner_directory", False)
    monkeypatch.setattr(s, "feature_logistics_admin", False)
    monkeypatch.setattr(s, "llm_api_key", "")

    assert client.post("/logistics/quote/pickup", json={"zone": "Centro"}).status_code == 404
    assert client.post("/logistics/quote/delivery", json={"zone": "Centro"}).status_code == 404
    assert client.get("/admin/logistics/overview", headers=headers).status_code == 404
    # Flujo base sigue respondiendo 200
    assert client.get("/packages", headers=headers).status_code == 200
    # Número desconocido con flags apagados devuelve mensaje clásico
    with SessionLocal() as db:
        reply = agent_svc.handle_message(db, "59179998877", "quiero cotizar recojo a domicilio")
        assert reply["reply"] == agent_svc.NO_PKG_MSG
        assert qr_svc.hash_token("x")  # sanity check


def test_whatsapp_agent_logistics_conversations_and_courier_photo(client, monkeypatch):
    headers = _setup_owner(client)
    s = get_settings()
    monkeypatch.setattr(s, "llm_api_key", "")
    monkeypatch.setattr(s, "gemini_api_key", "")
    monkeypatch.setattr(s, "whatsapp_token", "")
    monkeypatch.setattr(s, "whatsapp_phone_id", "")

    # Crear repartidor aprobado
    rc = client.post(
        "/logistics/couriers/register",
        json={
            "phone": "59176660001",
            "name": "Pedro Copa",
            "vehicle_type": "moto",
            "zones": ["Centro"],
            "accepted_liability": True,
        },
    )
    cid = rc.json()["id"]
    client.patch(f"/admin/logistics/couriers/{cid}", headers=headers, json={"status": "activo"})

    with SessionLocal() as db:
        # Vendedor pide cotizar recojo por WhatsApp IA
        r_seller = agent_svc.handle_message(db, "59173334444", "Hola, quiero cotizar recojo a domicilio")
        assert r_seller["role"] == "seller"
        assert "cotizar_recojo" in r_seller["tools"]
        assert "Bs 12.00" in r_seller["reply"]

        # Repartidor envía foto de carnet (CI) por WhatsApp
        r_photo = agent_svc.handle_message(db, "59176660001", "[FOTO_WHATSAPP media_id=wa-ci-99] foto de mi carnet CI")
        assert r_photo["role"] == "courier"
        assert "adjuntar_documento_repartidor" in r_photo["tools"]
        assert "carnet" in r_photo["reply"].lower()
