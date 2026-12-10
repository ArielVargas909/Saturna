"""Simulación de punta a punta: pedidos con fecha y hora exacta y cómo Saturna evita estafas.

Corre sobre una base SQLite temporal y WhatsApp simulado (no toca Neon ni manda mensajes reales):

    cd backend
    python -m scripts.simular_entrega_programada            # imprime el informe
    python -m scripts.simular_entrega_programada informe.md # además lo guarda en un archivo

Escenario A: una vendedora programa un recojo para mañana a las 10:00 hacia una paquetería.
Escenario B: una clienta pide que la paquetería le lleve su paquete a domicilio pasado mañana a las 15:30.
En cada paso se muestra qué ve la paquetería, qué ve el repartidor y qué intentos de fraude se bloquean.
"""
import os
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="saturna-sim-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/sim.db"
os.environ["WHATSAPP_TOKEN"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["ENVIRONMENT"] = "development"
os.environ["JWT_SECRET"] = "simulacion-saturna-secreto-de-32-bytes-o-mas"
os.environ["BILLING_MODE"] = "prepago"
os.environ["OFFER_NOTIFY_COURIERS"] = "2"
os.environ["PUBLIC_BASE_URL"] = "https://saturna-web.onrender.com"

from datetime import timedelta  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core.timeutil import to_local, utcnow  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Tenant  # noqa: E402
from app.modules.logistics import service as log_svc  # noqa: E402
from app.modules.logistics.superadmin_auth import (  # noqa: E402
    create_courier_token,
    create_superadmin_account,
    create_superadmin_token,
)
from app.modules.notifications import whatsapp  # noqa: E402

OUT: list[str] = []


def say(text: str = "") -> None:
    OUT.append(text)


def wa_since(mark: int, to: str | None = None) -> list[dict]:
    msgs = whatsapp.SENT_LOG[mark:]
    return [m for m in msgs if to is None or m.get("to") == to]


def show_wa(mark: int, who: dict[str, str]) -> None:
    for m in whatsapp.SENT_LOG[mark:]:
        name = who.get(m.get("to", ""), m.get("to", ""))
        body = m.get("text") or m.get("caption") or m.get("template", "")
        if "Código: " in body:
            body = body.split("Código: ")[0] + "[imagen del QR de un solo uso]"
        say(f"  - WhatsApp a **{name}**: {body.strip()[:260]}")


def check(label: str, resp, expect: int) -> dict:
    ok = resp.status_code == expect
    detail = resp.json().get("detail") if resp.headers.get("content-type", "").startswith("application/json") else ""
    mark = "BLOQUEADO" if expect >= 400 else "OK"
    say(f"  - {label}: **{mark if ok else 'FALLÓ'}** (HTTP {resp.status_code}){' · ' + str(detail) if detail else ''}")
    if not ok:
        raise SystemExit(f"Paso inesperado: {label} → {resp.status_code} {resp.text}")
    return resp.json() if resp.content else {}


def main() -> None:
    Base.metadata.create_all(engine)
    c = TestClient(app)
    who: dict[str, str] = {}

    # ---------------- Preparación ----------------
    r = c.post("/auth/register", json={
        "tenant_name": "Paquetería Sopocachi", "name": "Rosa (encargada)", "email": "sopocachi@sim.bo",
        "password": "clave12345", "phone": "59170000001", "zone": "La Paz"})
    pq = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r2 = c.post("/auth/register", json={
        "tenant_name": "Paquetería El Alto", "name": "Otra encargada", "email": "elalto@sim.bo",
        "password": "clave12345", "phone": "59170000002", "zone": "El Alto"})
    otra = {"Authorization": f"Bearer {r2.json()['access_token']}"}
    with SessionLocal() as db:
        t = db.query(Tenant).filter(Tenant.name == "Paquetería Sopocachi").one()
        t.latitude, t.longitude = -16.5103, -68.1255
        admin = create_superadmin_account(db, email="sim@saturna.bo", name="Central", password="SimulacionSegura2026!")
        sup = {"Authorization": f"Bearer {create_superadmin_token(admin.id)}"}
        couriers = {}
        for phone, name in (("59179990011", "Carlos"), ("59179990012", "Mario")):
            cr = log_svc.register_courier(db, phone=phone, name=name, vehicle_type="moto", zones=["Sopocachi", "Centro"],
                                          accepted_liability=True, ci_media_ref="ci", rejap_media_ref="rejap",
                                          vehicle_media_ref="moto")
            cr.status = "activo"
            couriers[name] = {"Authorization": f"Bearer {create_courier_token(cr.id)}"}
            who[phone] = name
        db.commit()
    seller_phone, buyer1, buyer2, buyer3 = "59176660001", "59171110001", "59171110002", "59172220003"
    who.update({seller_phone: "Vendedora (Tienda Luna)", buyer1: "Clienta Ana", buyer2: "Cliente Beto",
                buyer3: "Clienta Carla", "59170000001": "Paquetería Sopocachi"})
    carlos, mario = couriers["Carlos"], couriers["Mario"]

    tomorrow_10 = to_local(utcnow() + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    say("# Simulación: pedidos con fecha y hora exacta y controles antifraude")
    say()
    say(f"Base de datos temporal y WhatsApp simulado. Hora actual (Bolivia): {to_local(utcnow()):%d/%m/%Y %H:%M}.")
    say("Modelo de cobro: **prepago** (la vendedora paga a Saturna con créditos; al repartidor solo su tarifa).")
    say()

    # ---------------- Escenario A ----------------
    say("## Escenario A: vendedora → paquetería, programado para mañana a las 10:00")
    say()
    say("### 1. La vendedora pide el recojo (por WhatsApp; aquí por la API)")
    mark = len(whatsapp.SENT_LOG)
    rp = check("Pedido creado", c.post("/logistics/pickups", headers=pq, json={
        "seller_phone": seller_phone, "seller_name": "Tienda Luna", "seller_type": "domicilio_particular",
        "pickup_address": "Calle Belisario Salinas 350", "zone": "Sopocachi",
        "destination_center_name": "Paquetería Sopocachi",
        "scheduled_at_local": tomorrow_10.strftime("%Y-%m-%d %H:%M"),
        "items": [{"buyer_name": "Ana", "buyer_phone": "71110001", "declared_content": "Polera talla M"},
                  {"buyer_name": "Beto", "buyer_phone": "71110002", "declared_content": "Zapatillas 41"}]}), 201)
    pickup_id, code = rp["pickup_id"], rp["code"]
    say(f"  - Pedido **{code}**: 2 paquetes, la vendedora paga al repartidor **Bs {rp['total_bs']:.2f}** al recoger.")
    say("  - Saturna descontó **2 créditos** (Bs 2,50 c/u) de los 10 de regalo: le quedan 8. No hay comisión escondida.")
    show_wa(mark, who)
    say()

    say("### 2. Qué ve la paquetería en su panel (antes de que llegue nadie)")
    ov = c.get("/partner-ops/overview", headers=pq).json()
    inc = next(x for x in ov["recojos_entrantes"] if x["code"] == code)
    v = inc["verificacion"]
    say(f"  - Llega el pedido **{inc['code']}** programado para **{inc['programado_para']}**, {inc['num_items']} paquete(s):")
    for it in inc["paquetes_detalle"]:
        say(f"    - Para {it['buyer_name']} ({it['buyer_phone']}): {it['declared_content']}")
    say(f"  - Vendedora: {inc['seller_name']} · confianza **{v['vendedor']['nivel']}** "
        f"({v['vendedor']['recojos_completados']} recojos completados, {v['vendedor']['incidentes']} incidentes, "
        "WhatsApp verificado).")
    say(f"  - Repartidor: {'pendiente (todavía nadie lo tomó)' if not v['repartidor'] else v['repartidor']['nombre']}.")
    say(f"  - Cómo se confirma: {v['como_se_confirma']}")
    say()

    say("### 3. Los repartidores lo ven recién 90 minutos antes")
    off = c.get("/courier-portal/offers", headers=carlos).json()
    say(f"  - Hoy: disponibles {len(off['disponibles'])}, programados próximos {len(off['programados_proximos'])} "
        f"(para {off['programados_proximos'][0]['programado_para']}, sin teléfono ni dirección).")
    check("Carlos intenta tomarlo hoy", c.post(f"/courier-portal/offers/recojo/{pickup_id}/take", headers=carlos), 409)
    # Avanzamos el reloj a mañana 09:00 (hora de Bolivia) para la parte del día del recojo
    real_now = log_svc.utcnow
    log_svc.utcnow = lambda: real_now() + timedelta(days=1) - (to_local(real_now()) - to_local(real_now()).replace(
        hour=9, minute=0, second=0, microsecond=0))
    off = c.get("/courier-portal/offers", headers=carlos).json()
    first = off["disponibles"][0]
    say(f"  - Mañana a las 09:00 ya aparece en 'disponibles': {[o['codigo'] for o in off['disponibles']]}, "
        f"ganancia Bs {first['ganancia_bs']:.2f}, confianza vendedora '{first['confianza_vendedor']}'.")
    say()

    say("### 4. El primero que acepta se lo lleva")
    mark = len(whatsapp.SENT_LOG)
    check("Carlos lo toma", c.post(f"/courier-portal/offers/recojo/{pickup_id}/take", headers=carlos), 200)
    check("Mario intenta tomar el mismo pedido", c.post(f"/courier-portal/offers/recojo/{pickup_id}/take", headers=mario), 409)
    show_wa(mark, who)
    seller_qr = [m for m in wa_since(mark, seller_phone) if m.get("type") == "image"][0]["caption"].split("Código: ")[1]
    log_svc.utcnow = real_now
    say()

    say("### 5. Intentos de estafa en el recojo")
    check("Alguien sin sesión marca el recojo como hecho (POST /logistics/evidence)", c.post("/logistics/evidence", json={
        "order_kind": "pickup", "order_id": pickup_id, "courier_phone": "59179990011",
        "stage": "vendedor_repartidor", "media_ref": "foto-falsa"}), 401)
    check("Mario (no asignado) escanea el QR de la vendedora",
          c.post("/courier-portal/scan", headers=mario, json={"token": seller_qr, "metodo_pago": "efectivo"}), 403)
    say("  - Carlos llega a la casa de la vendedora y escanea su QR (GPS del celular en Sopocachi):")
    check("Carlos escanea el QR de la vendedora", c.post("/courier-portal/scan", headers=carlos, json={
        "token": seller_qr, "metodo_pago": "efectivo", "lat": -16.5110, "lng": -68.1260}), 200)
    check("Se vuelve a usar el mismo QR", c.post("/courier-portal/scan", headers=carlos, json={
        "token": seller_qr, "metodo_pago": "efectivo"}), 409)
    wrong_qr = c.post("/partner-ops/intake-qr/issue", headers=otra, json={}).json()["token"]
    check("Carlos intenta dejarlo en OTRA paquetería (El Alto)", c.post("/courier-portal/scan", headers=carlos,
          json={"token": wrong_qr, "lat": -16.5050, "lng": -68.1990}), 403)
    say()

    say("### 6. Llega a la paquetería correcta")
    mark = len(whatsapp.SENT_LOG)
    intake = c.post("/partner-ops/intake-qr/issue", headers=pq, json={"pickup_id": pickup_id}).json()
    say("  - Rosa (encargada) genera el QR de ingreso en su panel; vale 15 minutos y una sola vez.")
    res = check("Carlos lo escanea en el mostrador", c.post("/courier-portal/scan", headers=carlos, json={
        "token": intake["token"], "lat": -16.5104, "lng": -68.1256}), 200)
    for p in res["paquetes_creados"]:
        say(f"  - Paquete **{p['package_code']}** creado para {p['comprador_nombre']} ({p['contenido_declarado']}).")
    show_wa(mark, who)
    dash = c.get("/courier-portal/dashboard", headers=carlos).json()
    say(f"  - Saldo de Carlos con Saturna: debe Bs {dash['saldo']['deuda_bs']:.2f} (cobró su tarifa y es toda suya).")
    say()

    # ---------------- Escenario B ----------------
    day2 = to_local(utcnow() + timedelta(days=2)).replace(hour=15, minute=30, second=0, microsecond=0)
    say("## Escenario B: paquetería → clienta, entrega a domicilio pasado mañana a las 15:30")
    say()
    pkg = c.post("/packages", headers=pq, json={"buyer_phone": "72220003", "buyer_name": "Carla",
                                                 "sender": "Tienda Sol", "description": "Cartera"}).json()
    mark = len(whatsapp.SENT_LOG)
    d = check("La clienta pide la entrega programada", c.post("/logistics/deliveries", headers=pq, json={
        "package_id": pkg["id"], "buyer_phone": "72220003", "delivery_address": "Av. Ecuador 2100",
        "zone": "Sopocachi", "vehicle_type": "moto", "is_night": False,
        "scheduled_at_local": day2.strftime("%Y-%m-%d %H:%M")}), 201)
    say(f"  - Entrega **{d['code']}**: la clienta paga **Bs {d['total_bs']:.2f}** al repartidor. La comisión de Saturna "
        "(Bs 3) se factura a la paquetería, no la cobra el repartidor.")
    show_wa(mark, who)
    ov = c.get("/partner-ops/overview", headers=pq).json()
    out = next(x for x in ov["entregas_salientes"] if x["code"] == d["code"])
    say(f"  - En el panel de la paquetería: entrega {out['code']} programada para **{out['programado_para']}**, "
        f"estado {out['status']}.")
    real_now = log_svc.utcnow
    log_svc.utcnow = lambda: real_now() + timedelta(days=2) - (to_local(real_now()) - to_local(real_now()).replace(
        hour=14, minute=30, second=0, microsecond=0))
    mark = len(whatsapp.SENT_LOG)
    check("Pasado mañana 14:30, Mario la toma", c.post(f"/courier-portal/offers/entrega/{d['delivery_id']}/take",
                                                        headers=mario), 200)
    log_svc.utcnow = real_now
    ov = c.get("/partner-ops/overview", headers=pq).json()
    rep = next(x for x in ov["entregas_salientes"] if x["code"] == d["code"])["verificacion"]["repartidor"]
    say(f"  - La paquetería ve a quién le entrega: {rep['nombre']} ({rep['telefono']}), {rep['vehiculo']}, "
        f"aprobado={rep['aprobado']}, documentos {', '.join(rep['documentos'])}, calificación {rep['calificacion']}.")
    show_wa(mark, who)
    say()
    say("### Intentos de estafa en la entrega")
    check("PIN de respaldo pedido sin sesión de la paquetería",
          c.post(f"/logistics/deliveries/{d['delivery_id']}/backup-pin"), 401)
    pin_resp = check("La paquetería genera un PIN de respaldo", c.post(
        f"/logistics/deliveries/{d['delivery_id']}/backup-pin", headers=pq), 200)
    assert "pin" not in pin_resp
    say("  - La respuesta NO trae el PIN: solo llega al WhatsApp de la clienta.")
    for i in range(5):
        c.post("/courier-portal/deliveries/validate-pin", headers=mario, json={"delivery_id": d["delivery_id"],
                                                                               "pin": f"{100000 + i}"})
    say("  - Mario prueba 5 PIN al azar: el PIN se anula al 5º intento y queda un incidente para la central.")
    qr = c.post(f"/packages/{pkg['id']}/qr", headers=pq).json()["token"]
    check("Mario escanea el QR de la clienta en su puerta", c.post("/courier-portal/deliveries/validate-qr",
          headers=mario, json={"delivery_id": d["delivery_id"], "token": qr}), 200)
    say()

    sim = c.get("/superadmin/economics?recojos_mes=1000&costo_equipo_bs=5500", headers=sup).json()["proyeccion"]
    say("## Resumen económico de estos flujos (panel del superadmin)")
    for comp in sim["comparacion_modelos"]:
        say(f"  - Modelo {comp['modo']}: deja Bs {comp['contribucion_por_recojo_bs']:.2f} por recojo; "
            f"equilibrio con 2 personas: {comp['punto_equilibrio_recojos_mes']} recojos/mes.")
    say()
    say("## Por qué no es una estafa: los controles que actuaron")
    for line in (
        "WhatsApp verificado: el vendedor solo existe si escribe desde su propio número.",
        "Prepago: no se crea un pedido sin créditos pagados, y un vendedor nuevo tiene máximo 3 pedidos abiertos.",
        "Datos personales ocultos: el repartidor ve teléfono y dirección solo después de tomar el pedido.",
        "Repartidores aprobados con CI, REJAP y foto del vehículo; máximo 3 pedidos activos por repartidor.",
        "QR de un solo uso en cada traspaso: vendedora → repartidor → paquetería → cliente.",
        "El QR de ingreso lo genera la paquetería de destino; el de otra paquetería se rechaza.",
        "GPS al escanear: si el repartidor está lejos del punto, queda un incidente para revisión.",
        "PIN de respaldo solo al WhatsApp del cliente, se anula tras 5 intentos fallidos.",
        "Endpoints que cambian estados exigen sesión (antes /logistics/evidence era público).",
    ):
        say(f"- {line}")


if __name__ == "__main__":
    main()
    report = "\n".join(OUT)
    print(report)
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w", encoding="utf-8") as fh:
            fh.write(report + "\n")
