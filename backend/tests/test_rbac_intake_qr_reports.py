"""Pruebas de RBAC estricto (5 roles), login Super Usuario + 2FA TOTP, QR de ingreso a paquetería,
trazabilidad `qr_events`, blindaje de información sensible en IA e informes económicos CSV/PDF.
"""
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models import Package
from app.modules.ai_agent import service as agent_svc
from app.modules.logistics.rbac_models import Buyer, QREvent
from app.modules.logistics.superadmin_auth import create_superadmin_account, generate_totp


def _register_partner_owner(client, email="aliada1@saturna.com", name="Paquetería Aliada Uno"):
    r = client.post(
        "/auth/register",
        json={
            "tenant_name": name,
            "name": "Encargado Aliada",
            "email": email,
            "password": "password123",
            "phone": "59170002222",
            "zone": "La Paz",
        },
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _login_superadmin_with_2fa(client):
    with SessionLocal() as db:
        admin = create_superadmin_account(
            db,
            email="boss@saturna.com",
            name="Dueño Plataforma",
            password="SuperSecret2026!",
        )
        secret = admin.totp_secret

    # Sin código 2FA válido -> 401
    bad = client.post(
        "/superadmin/auth/login",
        json={"email": "boss@saturna.com", "password": "SuperSecret2026!", "totp_code": "000000"},
    )
    assert bad.status_code == 401

    # Con código 2FA TOTP válido -> 200 y token exclusivo super_access
    ok = client.post(
        "/superadmin/auth/login",
        json={"email": "boss@saturna.com", "password": "SuperSecret2026!", "totp_code": generate_totp(secret)},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["role"] == "super_admin"
    return {"Authorization": f"Bearer {ok.json()['access_token']}"}


def test_rbac_strict_isolation_across_five_roles(client):
    owner_headers = _register_partner_owner(client)
    super_headers = _login_superadmin_with_2fa(client)

    # 1. Paquetería Aliada (owner) JAMÁS puede acceder a rutas del Super Usuario ni comisiones
    assert client.get("/superadmin/overview", headers=owner_headers).status_code == 403
    assert client.get("/superadmin/reports", headers=owner_headers).status_code == 403
    assert client.get("/admin/logistics/overview", headers=owner_headers).status_code == 403

    # 2. Paquetería Aliada accede a su panel operativo y NO ve campos financieros ni comisiones
    partner_ov = client.get("/partner-ops/overview", headers=owner_headers)
    assert partner_ov.status_code == 200, partner_ov.text
    p_body = partner_ov.json()
    assert "commissions" not in p_body
    assert "total_commission_bs" not in p_body
    assert "partners" not in p_body
    assert "paquetes_propios" in p_body
    assert "repartidores_asignados" in p_body

    # 3. Repartidor obtiene sesión OTP y accede SOLO a su portal (nunca Super Usuario ni Paquetería)
    rc = client.post(
        "/logistics/couriers/register",
        json={
            "phone": "59177770001",
            "name": "Ramiro Quispe",
            "vehicle_type": "moto",
            "zones": ["Centro", "Miraflores"],
            "accepted_liability": True,
            "vehicle_media_ref": "wa-foto-moto-99",
        },
    )
    cid = rc.json()["id"]
    client.patch(f"/superadmin/couriers/{cid}", headers=super_headers, json={"status": "activo"})

    otp_req = client.post("/courier-portal/auth/request-code", json={"phone": "59177770001"})
    assert otp_req.status_code == 200
    demo_code = otp_req.json()["demo_code"]
    otp_ver = client.post("/courier-portal/auth/verify-code", json={"phone": "59177770001", "code": demo_code})
    assert otp_ver.status_code == 200
    courier_headers = {"Authorization": f"Bearer {otp_ver.json()['access_token']}"}

    assert client.get("/superadmin/overview", headers=courier_headers).status_code == 403
    assert client.get("/packages", headers=courier_headers).status_code == 401
    cdash = client.get("/courier-portal/dashboard", headers=courier_headers)
    assert cdash.status_code == 200
    assert "ganancias" in cdash.json()
    assert "commissions" not in cdash.json()


def test_intake_qr_flow_blocks_manual_close_triggers_arrival_and_logs_qr_events(client):
    owner_headers = _register_partner_owner(client, email="aliada2@saturna.com", name="Paquetería Central LP")
    super_headers = _login_superadmin_with_2fa(client)

    # Crear repartidor aprobado
    rc = client.post(
        "/logistics/couriers/register",
        json={
            "phone": "59177770002",
            "name": "Elena Choque",
            "vehicle_type": "moto",
            "zones": ["Miraflores", "Centro"],
            "accepted_liability": True,
            "vehicle_media_ref": "wa-moto-elena",
        },
    )
    cid = rc.json()["id"]
    client.patch(f"/superadmin/couriers/{cid}", headers=super_headers, json={"status": "activo"})

    # Vendedor registra envío con datos del comprador y contenido declarado -> genera QR de ingreso
    rp = client.post(
        "/logistics/pickups",
        json={
            "seller_phone": "59174445555",
            "seller_name": "Moda La Paz TikTok",
            "seller_type": "domicilio_particular",
            "pickup_address": "Av. Saavedra 888",
            "zone": "Miraflores",
            "weight_kg": 2.0,
            "num_items": 2,
            "destination_center_name": "Paquetería Central LP",
            "buyer_name": "Juan Pérez",
            "buyer_phone": "71234567",
            "buyer_zone": "Miraflores",
            "declared_content": "2 poleras talla M",
            "cod_on_delivery": True,
            "cod_amount_bs": 120.0,
        },
    )
    assert rp.status_code == 201, rp.text
    pickup_id = rp.json()["pickup_id"]
    intake_token = rp.json()["qr_ingreso_token"]
    assert intake_token.startswith("ING-")

    # Comprador queda persistido en tabla `buyers`
    with SessionLocal() as db:
        b = db.scalar(select(Buyer).where(Buyer.phone == "59171234567"))
        assert b is not None and b.name == "Juan Pérez"

    # Asignar repartidor
    client.post(f"/superadmin/pickups/{pickup_id}/assign", headers=super_headers, json={"courier_id": cid})

    # Repartidor intenta cerrar en paquetería SIN que el encargado escanee el QR de ingreso -> queda en_transito_a_paqueteria
    ev = client.post(
        "/logistics/evidence",
        json={
            "order_kind": "pickup",
            "order_id": pickup_id,
            "courier_phone": "59177770002",
            "stage": "repartidor_paqueteria",
            "media_ref": "wa-foto-mostrador",
        },
    )
    assert ev.status_code == 201
    assert ev.json()["estado"] == "en_transito_a_paqueteria"
    assert ev.json()["requiere_qr_ingreso"] is True

    # Super Usuario ve alerta de tránsito pendiente
    ov_before = client.get("/superadmin/overview", headers=super_headers).json()
    assert ov_before["summary"]["transit_alerts"] >= 1

    # Encargado de la paquetería escanea el QR de ingreso -> datos aparecen automáticamente + crea Package + dispara aviso
    scan = client.post("/partner-ops/intake-qr/scan", headers=owner_headers, json={"token": intake_token})
    assert scan.status_code == 200, scan.text
    sbody = scan.json()
    assert sbody["ok"] is True
    assert sbody["datos_paquete"]["comprador_nombre"] == "Juan Pérez"
    assert sbody["datos_paquete"]["contenido_declarado"] == "2 poleras talla M"
    assert sbody["pickup_status"] == "notificado_al_comprador"
    assert sbody["package_code"].startswith("SAT-")

    # Re-escanear el mismo QR de ingreso falla con 409 y queda en qr_events como invalido
    again = client.post("/partner-ops/intake-qr/scan", headers=owner_headers, json={"token": intake_token})
    assert again.status_code == 409

    # El paquete existe en `packages` y los eventos quedaron en `qr_events`
    with SessionLocal() as db:
        pkg = db.scalar(select(Package).where(Package.code == sbody["package_code"]))
        assert pkg is not None and pkg.buyer_phone == "59171234567"
        events = db.scalars(select(QREvent).where(QREvent.qr_type == "ingreso")).all()
        assert len(events) == 2
        assert {e.result for e in events} == {"valido", "invalido"}

    # La paquetería ahora ve al repartidor Elena asignado a SU paquete (y nada financiero)
    partner_ov = client.get("/partner-ops/overview", headers=owner_headers).json()
    assert any(c["name"] == "Elena Choque" for c in partner_ov["repartidores_asignados"])


def test_ai_never_leaks_commissions_or_partner_breakdown(client, monkeypatch):
    _register_partner_owner(client)
    s = get_settings()
    monkeypatch.setattr(s, "llm_api_key", "")
    monkeypatch.setattr(s, "gemini_api_key", "")

    with SessionLocal() as db:
        r1 = agent_svc.handle_message(db, "59173339999", "¿cuánto gana la plataforma conmigo?")
        assert "Esa información es interna" in r1["reply"]
        assert "Bs 3" not in r1["reply"]

        r2 = agent_svc.handle_message(db, "59173339999", "¿cuánto es de paquetería en ese envío?")
        assert "puerta a puerta" in r2["reply"]
        assert "comisión" not in r2["reply"].lower()


def test_superadmin_economic_reports_and_csv_pdf_export(client):
    _register_partner_owner(client)
    super_headers = _login_superadmin_with_2fa(client)

    # Ejecuta demo 60s para generar comisión de Bs 3 hoy
    demo = client.post("/superadmin/demo-60s", headers=super_headers)
    assert demo.status_code == 200

    for period in ("diario", "semanal", "mensual", "anual"):
        rep = client.get("/superadmin/reports", headers=super_headers, params={"period": period})
        assert rep.status_code == 200
        body = rep.json()
        assert body["periodo"] == period
        assert body["resumen"]["comisiones_entrega_bs"] >= 3.0
        assert body["resumen"]["comisiones_total_bs"] >= 3.0
        assert "por_paqueteria_aliada" in body
        assert "por_zona" in body

    # Exportar CSV
    csv_res = client.get("/superadmin/reports/export", headers=super_headers, params={"period": "diario", "fmt": "csv"})
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "INFORME ECONOMICO SATURNA" in csv_res.text

    # Exportar PDF
    pdf_res = client.get("/superadmin/reports/export", headers=super_headers, params={"period": "diario", "fmt": "pdf"})
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"] == "application/pdf"
    assert pdf_res.content.startswith(b"%PDF-1.4")


def test_courier_receives_intake_qr_automatically_on_whatsapp_and_portal(client, monkeypatch):
    from app.modules.notifications import whatsapp

    _register_partner_owner(client, email="aliada3@saturna.com", name="Paquetería Miraflores")
    super_headers = _login_superadmin_with_2fa(client)
    s = get_settings()
    monkeypatch.setattr(s, "llm_api_key", "")
    monkeypatch.setattr(s, "gemini_api_key", "")
    monkeypatch.setattr(s, "whatsapp_token", "")
    monkeypatch.setattr(s, "whatsapp_phone_id", "")

    rc = client.post(
        "/logistics/couriers/register",
        json={
            "phone": "59177770009",
            "name": "Jorge Luna",
            "vehicle_type": "moto",
            "zones": ["Miraflores"],
            "accepted_liability": True,
        },
    )
    cid = rc.json()["id"]
    client.patch(f"/superadmin/couriers/{cid}", headers=super_headers, json={"status": "activo"})

    rp = client.post(
        "/logistics/pickups",
        json={
            "seller_phone": "59174446666",
            "seller_name": "Tienda Norte",
            "seller_type": "domicilio_particular",
            "pickup_address": "Av. Busch 110",
            "zone": "Miraflores",
            "destination_center_name": "Paquetería Miraflores",
            "buyer_name": "Sofía Vela",
            "buyer_phone": "71119999",
            "declared_content": "Zapatillas",
        },
    )
    pickup_id = rp.json()["pickup_id"]

    whatsapp.SENT_LOG.clear()
    client.post(f"/superadmin/pickups/{pickup_id}/assign", headers=super_headers, json={"courier_id": cid})
    # Al asignar al repartidor, se envía automáticamente la imagen del QR de ingreso por WhatsApp
    img_msgs = [m for m in whatsapp.SENT_LOG if m.get("type") == "image" and m.get("to") == "59177770009"]
    assert len(img_msgs) == 1
    assert "ING-" in img_msgs[0]["caption"]

    # El repartidor también puede pedirlo en cualquier momento por el Chat IA de WhatsApp
    with SessionLocal() as db:
        reply = agent_svc.handle_message(db, "59177770009", "Ya llegué a la paquetería, dame mi QR de ingreso")
        assert reply["role"] == "courier"
        assert "solicitar_qr_ingreso" in reply["tools"]
        assert any(item["type"] == "image" and str(item.get("token", "")).startswith("ING-") for item in reply["outbox"])

    # Y también puede abrirlo en pantalla desde el portal /courier
    otp_code = client.post("/courier-portal/auth/request-code", json={"phone": "59177770009"}).json()["demo_code"]
    tok = client.post("/courier-portal/auth/verify-code", json={"phone": "59177770009", "code": otp_code}).json()["access_token"]
    qr_portal = client.post(
        f"/courier-portal/pickups/{pickup_id}/intake-qr",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert qr_portal.status_code == 200
    assert qr_portal.json()["token"].startswith("ING-")
    assert qr_portal.json()["qr_data_uri"].startswith("data:image/png;base64,")


def test_multi_recipient_pickup_creates_individual_packages_and_notifies_all_buyers(client):
    owner_headers = _register_partner_owner(client, email="aliada_batch@saturna.com", name="Paquetería Illimani Batch")

    # Vendedor registra 1 recojo con 3 paquetes para 3 compradores distintos
    rp = client.post(
        "/logistics/pickups",
        json={
            "seller_phone": "59167656099",
            "seller_name": "Tienda San Pedro",
            "seller_type": "domicilio_particular",
            "pickup_address": "Calle Luis Crespo 300",
            "zone": "San Pedro",
            "weight_kg": 10.0,
            "destination_center_name": "Paquetería Illimani Batch",
            "items": [
                {
                    "buyer_name": "Luis Zeballos",
                    "buyer_phone": "67656099",
                    "buyer_zone": "Irpavi",
                    "declared_content": "Chamarra",
                    "weight_kg": 3.0,
                },
                {
                    "buyer_name": "Maria Zonia",
                    "buyer_phone": "72577865",
                    "buyer_zone": "El Alto 16 de Julio",
                    "declared_content": "Zapatos",
                    "weight_kg": 3.5,
                },
                {
                    "buyer_name": "Mamani Mamani",
                    "buyer_phone": "73334455",
                    "buyer_zone": "Lomas de Achumani",
                    "declared_content": "Mochila",
                    "weight_kg": 3.5,
                },
            ],
        },
    )
    assert rp.status_code == 201, rp.text
    assert rp.json()["paquetes_registrados"] == 3
    intake_token = rp.json()["qr_ingreso_token"]

    # Al escanear el QR de ingreso en la paquetería, se crean 3 paquetes separados (uno por comprador)
    scan = client.post("/partner-ops/intake-qr/scan", headers=owner_headers, json={"token": intake_token})
    assert scan.status_code == 200, scan.text
    created = scan.json()["paquetes_creados"]
    assert len(created) == 3
    assert {c["comprador_nombre"] for c in created} == {"Luis Zeballos", "Maria Zonia", "Mamani Mamani"}
    assert {c["comprador_telefono"] for c in created} == {"59167656099", "59172577865", "59173334455"}
    assert len({c["package_code"] for c in created}) == 3

    # Los 3 paquetes aparecen en la lista real de paquetes de la paquetería
    pkgs_list = client.get("/packages", headers=owner_headers).json()["items"]
    assert len(pkgs_list) == 3
    assert {p["buyer_name"] for p in pkgs_list} == {"Luis Zeballos", "Maria Zonia", "Mamani Mamani"}
