# Saturna — Módulos Aditivos de Primera y Última Milla, RBAC y Feature Flags

Este documento explica cómo activar/desactivar cada capa aditiva sin afectar el flujo base de paquetería, los portales RBAC, las plantillas **Utility** para Meta WhatsApp Cloud API y el guión de demo de 60 segundos.

---

## 1. Feature Flags (100% aditivos)

Configurables vía variables de entorno en `.env` o en Render (`saturna-web`):

| Variable | Por defecto | Qué habilita |
|---|---|---|
| `FEATURE_FIRST_MILE_PICKUP` | `true` | Registro de vendedores/compradores, cotizador y pedidos de recojo a domicilio (primera milla). |
| `FEATURE_LAST_MILE_DELIVERY` | `true` | Opción de entrega a domicilio al avisar llegada, cotizador última milla y validación QR/PIN por repartidor. |
| `FEATURE_COURIERS` | `true` | Registro de repartidores por WhatsApp (CI/REJAP/vehículo), fotos de evidencia y calificaciones. |
| `FEATURE_PARTNER_DIRECTORY` | `true` | Directorio curado de paqueterías aliadas y recomendación IA por zona/peso. |
| `FEATURE_SUPERADMIN_PANEL` | `true` | Login separado + 2FA TOTP del Super Usuario, informes económicos (diario/semanal/mensual/anual) y exportación CSV/PDF. |
| `FEATURE_INTAKE_QR` | `true` | QR de ingreso a paquetería (tipo 1): escaneo sin captura manual + disparo automático del aviso al comprador. |
| `FEATURE_PARTNER_OPS_PANEL` | `true` | Panel operativo `/partner-ops` exclusivo para paqueterías aliadas (sin comisiones ni precios ajenos). |
| `FEATURE_COURIER_PORTAL` | `true` | Web App ligera `/courier` para repartidores (acceso OTP WhatsApp, sin app nativa). |
| `FEATURE_QR_EVENTS` | `true` | Bitácora auditable `qr_events` para los 3 tipos de QR (`ingreso`, `retiro`, `entrega_domicilio`). |
| `FEATURE_LOGISTICS_ADMIN` | `true` | Rutas administrativas `/admin/logistics/*` (restringidas únicamente a Super Usuario). |
| `INTERNAL_USD_BOB_RATE` | `12.10` | Referencia interna Bs/USD solo en reportes del Super Usuario (jamás mostrada al cliente). |

> Si apagas estos flags (`false`), la plataforma opera exactamente igual que el sistema base de paquetería con QR en mostrador.

---

## 2. Portales RBAC (Acceso separado por rol)

- **Super Usuario (login separado + 2FA TOTP):** `/#/superadmin`
  - Informes económicos (`diario`, `semanal`, `mensual`, `anual`), exportación **CSV/PDF**, comisiones (`Bs 3` recojo / `Bs 3` entrega / `Bs 0` recepción), facturación por paquetería aliada, margen por zona, alertas `en_transito_a_paqueteria`, despacho manual, aprobación de repartidores y auditoría `qr_events`.
- **Paquetería Aliada (panel operativo):** `/#/partner-ops` (dentro del login de paquetería)
  - Escáner de **QR de ingreso**, sus propios paquetes con contenido declarado y **solo** los repartidores asignados a sus paquetes. Cero comisiones y cero precios de otras aliadas.
- **Repartidor (web ligera sin app nativa):** `/#/courier` (o directamente desde el Chat IA de WhatsApp)
  - Acceso con teléfono + código temporal de 6 dígitos enviado por WhatsApp. Solo sus pedidos asignados, dirección/contacto ocultos al finalizar y sus propias ganancias.

---

## 3. Plantillas WhatsApp recomendadas (Categoría: **UTILITY**)

Regístralas en **Meta WhatsApp Manager** como categoría **Utility** (evitar *Marketing*). Idioma: `es`.

- **a) `recojo_repartidor_asignado` (vendedor):** `Hola {{1}}, asignamos al repartidor {{2}} ({{3}}) para tu recojo {{4}}. Destino: {{5}}.`
- **b) `entrega_repartidor_asignado` (cliente final):** `Hola {{1}}, tu entrega a domicilio {{2}} ya tiene repartidor asignado: {{3}} ({{4}}). Ten listo tu QR de uso único al recibir.`
- **c) `entrega_completada` (cliente final):** `Confirmamos la entrega a domicilio de tu pedido {{1}} el {{2}}. Tu QR quedó invalidado. Responde del 1 al 5 para calificar al repartidor.`
- **d) `nuevo_pedido_repartidor` (repartidor):** `Nuevo pedido asignado {{1}} ({{2}}). Zona: {{3}}. Responde a este chat para ver los detalles activos y enviar tu foto de evidencia.`
- **e) `paquete_entregado_paqueteria` (vendedor):** `Confirmamos que tu paquete {{1}} ingresó en {{2}} el {{3}} y ya avisamos al comprador. Responde del 1 al 5 para calificar al repartidor.`
- **f) Ingreso por QR en paquetería:** al escanear el QR de ingreso, se dispara automáticamente la plantilla **existente** `WHATSAPP_TEMPLATE_ARRIVAL` hacia el comprador sin modificar el flujo base.

---

## 4. Migración y Seeds en Base de Datos

Desde `Saturna-main/backend/`:

```bash
alembic upgrade head
python -m scripts.seed_logistics
python -m scripts.seed_superadmin
```

`seed_superadmin` imprime el secreto Base32 y URI `otpauth://` para vincular Google Authenticator o Authy en el primer ingreso.

---

## 5. Guión de Demo de 60 Segundos (Feria)

1. Inicia sesión en `/#/superadmin` con correo, contraseña y código 2FA de 6 dígitos.
2. Haz clic en **▶ Demo 60s Feria** (o ejecuta los pasos en vivo con 3 teléfonos):
   - **1–2.** Llega el paquete a paquetería (o se escanea el QR de ingreso en `/#/partner-ops`) y la IA notifica al cliente final.
   - **3–4.** El cliente pide entrega a domicilio; la IA cotiza solo el total y se asigna al repartidor verificado.
   - **5–6.** El repartidor escanea el QR del cliente; la IA confirma **"Entrega registrada, QR invalidado"** y queda registrado en `qr_events`.
   - **7–8.** Se registra la comisión de **Bs 3.00** y aparece de inmediato en el **Informe Diario** del Super Usuario (exportable a CSV y PDF).
