# Simulación: pedidos con fecha y hora exacta y controles antifraude

Base de datos temporal y WhatsApp simulado. Hora actual (Bolivia): 10/12/2026 09:14.
Modelo de cobro: **prepago** (la vendedora paga a Saturna con créditos; al repartidor solo su tarifa).

## Escenario A: vendedora → paquetería, programado para mañana a las 10:00

### 1. La vendedora pide el recojo (por WhatsApp; aquí por la API)
  - Pedido creado: **OK** (HTTP 201)
  - Pedido **REC-NP9W2M**: 2 paquetes, la vendedora paga al repartidor **Bs 13.00** al recoger.
  - Saturna descontó **2 créditos** (Bs 2,50 c/u) de los 10 de regalo: le quedan 8. No hay comisión escondida.
  - WhatsApp a **Carlos**: 🛵 Pedido disponible REC-NP9W2M: recojo en Sopocachi → Paquetería Sopocachi, 2 paquete(s), ganas Bs 13.00, programado para el 11/12/2026 a las 10:00.
El primero que lo toma se lo lleva: https://saturna-app.onrender.com/r/portal/?tel=79990011
  - WhatsApp a **Mario**: 🛵 Pedido disponible REC-NP9W2M: recojo en Sopocachi → Paquetería Sopocachi, 2 paquete(s), ganas Bs 13.00, programado para el 11/12/2026 a las 10:00.
El primero que lo toma se lo lleva: https://saturna-app.onrender.com/r/portal/?tel=79990012

### 2. Qué ve la paquetería en su panel (antes de que llegue nadie)
  - Llega el pedido **REC-NP9W2M** programado para **11/12/2026 10:00**, 2 paquete(s):
    - Para Ana (59171110001): Polera talla M
    - Para Beto (59171110002): Zapatillas 41
  - Vendedora: Tienda Luna · confianza **nuevo** (0 recojos completados, 0 incidentes, WhatsApp verificado).
  - Repartidor: pendiente (todavía nadie lo tomó).
  - Cómo se confirma: El paquete solo queda ingresado cuando TÚ generas el QR de ingreso y el repartidor asignado lo escanea aquí. Un QR de otra paquetería o de otro repartidor se rechaza.

### 3. Los repartidores lo ven recién 90 minutos antes
  - Hoy: disponibles 0, programados próximos 1 (para 11/12/2026 10:00, sin teléfono ni dirección).
  - Carlos intenta tomarlo hoy: **BLOQUEADO** (HTTP 409) · Este recojo programado se puede tomar desde el 11/12 a las 08:30.
  - Mañana a las 09:00 ya aparece en 'disponibles': ['REC-NP9W2M'], ganancia Bs 13.00, confianza vendedora 'nuevo'.

### 4. El primero que acepta se lo lleva
  - Carlos lo toma: **OK** (HTTP 200)
  - Mario intenta tomar el mismo pedido: **BLOQUEADO** (HTTP 409) · Otro repartidor ya tomó este pedido.
  - WhatsApp a **Vendedora (Tienda Luna)**: ¡Listo! Asignamos a Carlos (moto) para tu recojo REC-NP9W2M (destino: Paquetería Sopocachi), programado para el 11/12/2026 a las 10:00. Cuando llegue, muéstrale este QR al entregarle el paquete (uso único) y págale Bs 13.00 en efectivo o con QR. [imagen del QR
  - WhatsApp a **Carlos**: Nuevo pedido de RECOJO #1 (REC-NP9W2M): recoge en Calle Belisario Salinas 350 (Sopocachi), vendedor Tienda Luna (59176660001), 2 paquete(s).
🗓️ PROGRAMADO para 11/12/2026 10:00: llega a esa hora.
Cobra al vendedor Bs 13.00 (efectivo o QR) al recoger.
Llevar a:

### 5. Intentos de estafa en el recojo
  - Alguien sin sesión marca el recojo como hecho (POST /logistics/evidence): **BLOQUEADO** (HTTP 401) · Acceso restringido: requiere sesión de repartidor
  - Mario (no asignado) escanea el QR de la vendedora: **BLOQUEADO** (HTTP 403) · Este QR es de un pedido que no está asignado a ti.
  - Carlos llega a la casa de la vendedora y escanea su QR (GPS del celular en Sopocachi):
  - Carlos escanea el QR de la vendedora: **OK** (HTTP 200)
  - Se vuelve a usar el mismo QR: **BLOQUEADO** (HTTP 409) · Este QR ya fue usado.
  - Carlos intenta dejarlo en OTRA paquetería (El Alto): **BLOQUEADO** (HTTP 403) · Este paquete va a Paquetería Sopocachi, no a Paquetería El Alto.

### 6. Llega a la paquetería correcta
  - Rosa (encargada) genera el QR de ingreso en su panel; vale 15 minutos y una sola vez.
  - Carlos lo escanea en el mostrador: **OK** (HTTP 200)
  - Paquete **SAT-GLPKBG** creado para Ana (Polera talla M).
  - Paquete **SAT-5BC7CQ** creado para Beto (Zapatillas 41).
  - WhatsApp a **Clienta Ana**: aviso_llegada
  - WhatsApp a **Cliente Beto**: aviso_llegada
  - WhatsApp a **Vendedora (Tienda Luna)**: ¡Confirmado! Ingresaron 2 paquete(s) de tu recojo REC-NP9W2M en Paquetería Sopocachi: SAT-GLPKBG (Ana), SAT-5BC7CQ (Beto). Ya avisamos automáticamente a cada comprador.
  - Saldo de Carlos con Saturna: debe Bs 0.00 (cobró su tarifa y es toda suya).

## Escenario B: paquetería → clienta, entrega a domicilio pasado mañana a las 15:30

  - La clienta pide la entrega programada: **OK** (HTTP 201)
  - Entrega **ENT-JMTM23**: la clienta paga **Bs 17.00** al repartidor. La comisión de Saturna (Bs 3) se factura a la paquetería, no la cobra el repartidor.
  - WhatsApp a **Carlos**: 🛵 Entrega disponible ENT-JMTM23 a Sopocachi, ganas Bs 12.00, programado para el 12/12/2026 a las 15:30.
El primero que lo toma se lo lleva: https://saturna-app.onrender.com/r/portal/?tel=79990011
  - WhatsApp a **Mario**: 🛵 Entrega disponible ENT-JMTM23 a Sopocachi, ganas Bs 12.00, programado para el 12/12/2026 a las 15:30.
El primero que lo toma se lo lleva: https://saturna-app.onrender.com/r/portal/?tel=79990012
  - En el panel de la paquetería: entrega ENT-JMTM23 programada para **12/12/2026 15:30**, estado pendiente_asignacion.
  - Pasado mañana 14:30, Mario la toma: **OK** (HTTP 200)
  - La paquetería ve a quién le entrega: Mario (59179990012), moto, aprobado=True, documentos ci, rejap, vehiculo, calificación 5.0.
  - WhatsApp a **Clienta Carla**: ¡Asignamos repartidor para tu entrega ENT-JMTM23! Mario (moto) recogerá tu paquete y te lo llevará a domicilio. Ten listo tu QR de un solo uso para validar la entrega.
  - WhatsApp a **Mario**: Nuevo pedido de ENTREGA #1 (ENT-JMTM23): entrega en Av. Ecuador 2100 (Sopocachi), cliente CARLA (59172220003). Recuerda enviar foto al retirar y escanear el QR del cliente al entregar.
Mira el estado de tu pedido y escanea el QR del cliente aquí: https://satur

### Intentos de estafa en la entrega
  - PIN de respaldo pedido sin sesión de la paquetería: **BLOQUEADO** (HTTP 401) · Falta el token de acceso
  - La paquetería genera un PIN de respaldo: **OK** (HTTP 200)
  - La respuesta NO trae el PIN: solo llega al WhatsApp de la clienta.
  - Mario prueba 5 PIN al azar: el PIN se anula al 5º intento y queda un incidente para la central.
  - Mario escanea el QR de la clienta en su puerta: **OK** (HTTP 200)

## Resumen económico de estos flujos (panel del superadmin)
  - Modelo prepago: deja Bs 3.69 por recojo; equilibrio con 2 personas: 1721 recojos/mes.
  - Modelo comision: deja Bs 1.74 por recojo; equilibrio con 2 personas: 3650 recojos/mes.

## Por qué no es una estafa: los controles que actuaron
- WhatsApp verificado: el vendedor solo existe si escribe desde su propio número.
- Prepago: no se crea un pedido sin créditos pagados, y un vendedor nuevo tiene máximo 3 pedidos abiertos.
- Datos personales ocultos: el repartidor ve teléfono y dirección solo después de tomar el pedido.
- Repartidores aprobados con CI, REJAP y foto del vehículo; máximo 3 pedidos activos por repartidor.
- QR de un solo uso en cada traspaso: vendedora → repartidor → paquetería → cliente.
- El QR de ingreso lo genera la paquetería de destino; el de otra paquetería se rechaza.
- GPS al escanear: si el repartidor está lejos del punto, queda un incidente para revisión.
- PIN de respaldo solo al WhatsApp del cliente, se anula tras 5 intentos fallidos.
- Endpoints que cambian estados exigen sesión (antes /logistics/evidence era público).
