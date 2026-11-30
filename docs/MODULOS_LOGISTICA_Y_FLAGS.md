# Saturna — Módulos Aditivos de Primera y Última Milla (La Paz)

Este documento describe cómo activar/desactivar los módulos aditivos sin alterar el flujo base de paquetería, las plantillas **Utility** recomendadas para Meta WhatsApp Cloud API y el guión de demostración de 60 segundos.

---

## 1. Feature Flags (100% aditivos)

Configurables vía variables de entorno en `.env` (local) o en Render (`saturna-web`):

| Variable | Por defecto | Qué habilita |
|---|---|---|
| `FEATURE_FIRST_MILE_PICKUP` | `true` | Registro de vendedores, cotizador y pedidos de recojo a domicilio (primera milla). |
| `FEATURE_LAST_MILE_DELIVERY` | `true` | Opción de entrega a domicilio al avisar llegada, cotizador última milla, validación QR/PIN por repartidor. |
| `FEATURE_COURIERS` | `true` | Registro de repartidores por WhatsApp (CI/REJAP/vehículo), recepción de fotos por webhook, evidencias y calificaciones. |
| `FEATURE_PARTNER_DIRECTORY` | `true` | Directorio curado de paqueterías aliadas y recomendaciones IA por zona/peso. |
| `FEATURE_LOGISTICS_ADMIN` | `true` | Endpoints `/admin/logistics/*` y vista **Logística** en el panel web del propietario. |
| `INTERNAL_USD_BOB_RATE` | `12.10` | Referencia contable interna Bs/USD (no se muestra al cliente final). |

> Si pones los 5 flags en `false`, el sistema se comporta **exactamente igual** que la versión base de paquetería con QR en mostrador.

---

## 2. Reglas de Tarifas y Comisiones (Bs)

### Primera milla — Recojo del vendedor (`POST /logistics/quote/pickup`)
- **Base:** Bs 8 (`local_comercial`) / Bs 12 (`domicilio_particular`).
- **Distancia:** +Bs 1.50/km fuera del radio urbano consolidado (`Centro`, `Miraflores`, `Sopocachi`, `San Pedro`, `San Jorge`).
- **Peso / volumen:** +Bs 3 si supera 5 kg o es voluminoso.
- **Lote:** +Bs 1 por cada artículo adicional al primero.
- **Ventana horaria restringida:** +Bs 3.
- **Comisión de plataforma:** **Bs 3** (registrada por separado en `platform_commissions`).

### Última milla — Entrega al cliente (`POST /logistics/quote/delivery`)
- **Base:** Bs 12 (`moto`) / Bs 10 (`bici`) en zona urbana consolidada.
- **Distancia:** +Bs 2/km adicional.
- **Nocturno (después de las 20:00 hora Bolivia):** +Bs 4.
- **Comisión de plataforma:** **Bs 3** (registrada por separado).
- **Recepción en paquetería:** **Bs 0** (sin comisión a la paquetería en esta etapa).

---

## 3. Plantillas WhatsApp recomendadas (Categoría: **UTILITY**)

Regístralas en **Meta WhatsApp Manager** como categoría **Utility** (evitar *Marketing* para mantener el costo mínimo y aprobación rápida). Idioma: `es`.

### a) `recojo_repartidor_asignado` (al vendedor)
> Hola {{1}}, asignamos al repartidor {{2}} ({{3}}) para tu recojo {{4}}. Destino: {{5}}. Te avisaremos cuando retire tu paquete.

Variables: `{{1}}` nombre vendedor, `{{2}}` nombre repartidor, `{{3}}` moto/bici, `{{4}}` código `REC-XXXXXX`, `{{5}}` paquetería destino.

### b) `entrega_repartidor_asignado` (al cliente final)
> Hola {{1}}, tu entrega a domicilio {{2}} ya tiene repartidor asignado: {{3}} ({{4}}). Ten listo tu QR de uso único al recibir tu paquete.

Variables: `{{1}}` nombre cliente, `{{2}}` código `ENT-XXXXXX`, `{{3}}` nombre repartidor, `{{4}}` moto/bici.

### c) `entrega_completada` (al cliente final)
> Confirmamos la entrega a domicilio de tu pedido {{1}} el {{2}}. Tu QR de uso único quedó invalidado. Responde del 1 al 5 para calificar al repartidor.

Variables: `{{1}}` código `ENT-XXXXXX`, `{{2}}` fecha y hora Bolivia.

### d) `nuevo_pedido_repartidor` (al repartidor)
> Nuevo pedido asignado {{1}} ({{2}}). Zona: {{3}}. Responde a este chat para ver los detalles activos y enviar tu foto de evidencia.

Variables: `{{1}}` código `REC-` o `ENT-`, `{{2}}` tipo (`Recojo` / `Entrega`), `{{3}}` zona.

### e) `paquete_entregado_paqueteria` (al vendedor)
> Confirmamos que tu paquete {{1}} fue entregado en {{2}} el {{3}} con foto de evidencia. Responde del 1 al 5 para calificar al repartidor.

Variables: `{{1}}` código `REC-XXXXXX`, `{{2}}` paquetería destino, `{{3}}` fecha y hora Bolivia.

---

## 4. Migración y Seed en Base de Datos

Desde `Saturna-main/backend/`:

```bash
alembic upgrade head
python -m scripts.seed_logistics
```

Esto crea las 14 tablas aditivas (revisión `0007`) y carga 5 paqueterías aliadas curadas en La Paz + 1 repartidor verificado de demo (`59179990001`), sin borrar ni tocar paquetes existentes.

---

## 5. Guión de Demo de 60 Segundos (Feria)

1. Inicia sesión como propietario en el panel web y abre la pestaña **Logística** (`/#/logistics`).
2. Haz clic en **▶ Probar Demo 60s** (o ejecuta `POST /admin/logistics/demo-60s`):
   - **0–10s:** Llega un paquete nuevo a la paquetería y se emite su QR de uso único.
   - **10–20s:** La IA notifica al cliente con opción de retiro en mostrador o entrega a domicilio.
   - **20–30s:** El cliente solicita entrega a domicilio en Sopocachi (moto); el cotizador calcula base Bs 12 + custodia + Bs 3 comisión.
   - **30–40s:** Se asigna al repartidor verificado (`Carlos Quispe`) y registra foto de retiro en paquetería.
   - **40–50s:** El repartidor llega al domicilio y escanea el QR del cliente; la IA responde **"Entrega registrada, QR invalidado"**.
   - **50–60s:** En las pestañas **Pedidos**, **Comisiones** e **Incidentes** del panel se verifica el estado `entregado`, el método `QR` y la comisión de **Bs 3.00** separada.
