import { API_BASE, ApiError } from "../../lib/api";

const SUPER_KEY = "saturna.superadmin.token";

export const superToken = {
  get: () => localStorage.getItem(SUPER_KEY),
  set: (t: string) => localStorage.setItem(SUPER_KEY, t),
  clear: () => localStorage.removeItem(SUPER_KEY),
};

async function superFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = superToken.get();
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "No hay conexión con el servidor.");
  }
  const body = await res.json().catch(() => null);
  if (res.status === 401 || res.status === 403) {
    if (token && path !== "/superadmin/auth/login") superToken.clear();
  }
  if (!res.ok) {
    const msg = typeof body?.detail === "string" ? body.detail : `Error ${res.status}`;
    throw new ApiError(res.status, msg);
  }
  return body as T;
}

export type ReportPeriod = "diario" | "semanal" | "mensual" | "anual";

export interface SuperAdminOverview {
  summary: {
    pickups_total: number;
    deliveries_total: number;
    couriers_active: number;
    couriers_pending: number;
    partners_active: number;
    sellers_total: number;
    open_incidents: number;
    transit_alerts: number;
    total_commission_bs: number;
    billing_mode?: "prepago" | "comision";
    credit_sales_bs?: number;
  };
  cobros?: {
    efectivo_bs: number;
    qr_bs: number;
    total_bs: number;
    cantidad: number;
    ultimos: Array<{
      codigo: string;
      pagador: string;
      metodo: string;
      monto_bs: number;
      fecha: string;
    }>;
  };
  transit_alerts: Array<{
    pickup_id: number;
    code: string;
    courier_name: string | null;
    destination: string;
    status: string;
  }>;
  pickups: Array<{
    id: number;
    code: string;
    status: string;
    seller_name: string;
    buyer_name: string;
    buyer_phone: string;
    declared_content: string;
    pickup_address: string;
    pickup_zone: string;
    destination_center_name: string;
    courier_name: string | null;
    intake_qr_validated: boolean;
    courier_fee_bs: number;
    center_fee_bs: number;
    platform_commission_bs: number;
    total_bs: number;
  }>;
  deliveries: Array<{
    id: number;
    code: string;
    status: string;
    buyer_name: string;
    buyer_phone: string;
    delivery_address: string;
    delivery_zone: string;
    vehicle_type: string;
    courier_name: string | null;
    validation_method: string;
    platform_commission_bs: number;
    total_bs: number;
  }>;
  couriers: Array<{
    id: number;
    phone: string;
    name: string;
    vehicle_type: string;
    zones: string[];
    status: "pendiente_verificacion" | "activo" | "suspendido";
    accepted_liability: boolean;
    avg_rating: number;
    rating_count: number;
    blocked_until: string | null;
    eligible: boolean;
    documents: Array<{ id: number; doc_type: string; media_ref: string; verified: boolean }>;
  }>;
  partners: Array<{
    id: number;
    name: string;
    zone: string;
    address: string;
    opening_hours: string;
    active: boolean;
    prices: Array<{
      weight_tier: "1-2kg" | "3-5kg" | "+5kg";
      min_price_bs: number;
      max_price_bs: number;
    }>;
  }>;
  commissions: Array<{
    id: number;
    order_kind: string;
    order_code: string;
    commission_bs: number;
    courier_fee_bs: number;
    center_fee_bs: number;
    created_at: string;
  }>;
  incidents: Array<{
    id: number;
    incident_type: string;
    detail: string;
    status: "abierto" | "resuelto";
    created_at: string;
  }>;
  qr_events: Array<{
    id: number;
    qr_type: string;
    scanned_by_role: string;
    scanned_by_phone: string;
    result: string;
    reason: string;
    created_at: string;
  }>;
}

export interface EconomicReport {
  periodo: ReportPeriod;
  desde_bo: string;
  hasta_bo: string;
  moneda: string;
  resumen: {
    modo_cobro?: "prepago" | "comision";
    creditos_vendidos_bs?: number;
    creditos_usados?: number;
    creditos_usados_bs?: number;
    creditos_regalados?: number;
    ingresos_saturna_bs?: number;
    ingresos_saturna_usd_ref?: number;
    comisiones_recojo_bs: number;
    comisiones_entrega_bs: number;
    comisiones_total_bs: number;
    comisiones_total_usd_ref: number;
    tipo_cambio_interno_ref: number;
    cantidad_comisiones: number;
    volumen_recojos: number;
    volumen_entregas: number;
    volumen_total_pedidos: number;
    facturacion_bruta_bs: number;
    ticket_promedio_bs: number;
  };
  por_paqueteria_aliada: Array<{
    paqueteria: string;
    pedidos: number;
    facturacion_paqueteria_bs: number;
    volumen_total_bs: number;
    comision_plataforma_bs: number;
  }>;
  por_zona: Array<{
    zona: string;
    pedidos: number;
    volumen_bs: number;
    comision_bs: number;
    margen_pct: number;
  }>;
}

export interface EconomicsParams {
  recojos_mes: number;
  paquetes_por_recojo: number;
  porcentaje_entrega: number;
  suscripciones_basico: number;
  suscripciones_premium: number;
  costo_equipo_bs: number;
  modo_cobro?: "" | "prepago" | "comision";
}

export interface UnitEconomics {
  modo: "prepago" | "comision";
  ingreso_bruto_por_recojo_bs: number;
  impuestos_bs: number;
  mensajes_whatsapp: number;
  whatsapp_bs: number;
  ia_bs: number;
  cobranza_perdida_bs: number;
  costo_variable_recojo_bs: number;
  contribucion_por_recojo_bs: number;
}

export interface EconomicsResult {
  proyeccion: {
    modo_cobro: "prepago" | "comision";
    supuestos: Record<string, number | string>;
    por_pedido: UnitEconomics;
    mensual: {
      entregas_domicilio: number;
      ingreso_servicio_bs: number;
      ingreso_comisiones_bs: number;
      ingreso_suscripciones_bs: number;
      impuestos_bs: number;
      costo_variable_bs: number;
      costo_fijo_bs: number;
      utilidad_bs: number;
    };
    punto_equilibrio_recojos_mes: number | null;
    punto_equilibrio_sin_suscripciones: number | null;
    comparacion_modelos: Array<{
      modo: "prepago" | "comision";
      ingreso_bruto_por_recojo_bs: number;
      contribucion_por_recojo_bs: number;
      punto_equilibrio_recojos_mes: number | null;
      riesgo_cobranza: boolean;
    }>;
    viable: boolean;
  };
  mes_actual: {
    mes: string;
    recojos: number;
    entregas: number;
    ingreso_comisiones_bs: number;
    ingreso_creditos_consumidos_bs: number;
    creditos_vendidos_bs: number;
    ingreso_suscripciones_bs: number;
    impuestos_bs: number;
    costo_variable_estimado_bs: number;
    costo_fijo_bs: number;
    utilidad_estimada_bs: number;
  };
}

export interface SellerCredits {
  modo_cobro: "prepago" | "comision";
  paquetes: Array<{ creditos: number; precio_bs: number; por_paquete_bs: number }>;
  vendedores: Array<{
    seller_id: number;
    nombre: string;
    telefono: string;
    creditos: number;
    comprado_bs: number;
    regalo?: number;
    comprados?: number;
    usados?: number;
    movimientos?: Array<{ fecha: string; motivo: string; creditos: number; pedido: string }>;
  }>;
}

export interface CourierBalance {
  courier_id: number;
  nombre: string;
  telefono: string;
  comisiones_en_efectivo_bs: number;
  cobrado_por_qr_para_repartidor_bs: number;
  liquidado_bs: number;
  deuda_bs: number;
  limite_bs: number;
  bloqueado_por_deuda: boolean;
}

export const superAdminApi = {
  courierBalances: () =>
    superFetch<{ limite_bs: number; repartidores: CourierBalance[] }>(
      "/superadmin/courier-balances",
    ),
  registerSettlement: (courierId: number, amount_bs: number, method: string, note = "") =>
    superFetch<CourierBalance & { ok: boolean }>(`/superadmin/couriers/${courierId}/settlements`, {
      method: "POST",
      body: JSON.stringify({ amount_bs, method, note }),
    }),
  sellerCredits: () => superFetch<SellerCredits>("/superadmin/seller-credits"),
  addSellerCredits: (sellerId: number, creditos: number, monto_bs: number, nota = "") =>
    superFetch<{ ok: boolean; creditos: number }>(`/superadmin/sellers/${sellerId}/credits`, {
      method: "POST",
      body: JSON.stringify({ creditos, monto_bs, nota }),
    }),
  revenueModel: (period: string) =>
    superFetch<RevenueModel>(`/superadmin/revenue-model?period=${period}`),
  economics: (p: EconomicsParams) =>
    superFetch<EconomicsResult>(
      `/superadmin/economics?${new URLSearchParams(
        Object.entries(p).map(([k, v]) => [k, String(v)]),
      ).toString()}`,
    ),
  login: (email: string, password: string, totp_code: string) =>
    superFetch<{ access_token: string; admin: { email: string; name: string } }>(
      "/superadmin/auth/login",
      {
        method: "POST",
        body: JSON.stringify({ email, password, totp_code }),
      },
    ),
  overview: () => superFetch<SuperAdminOverview>("/superadmin/overview"),
  report: (period: ReportPeriod) =>
    superFetch<EconomicReport>(`/superadmin/reports?period=${period}`),
  async downloadReport(period: ReportPeriod, fmt: "csv" | "pdf") {
    const token = superToken.get();
    const res = await fetch(`${API_BASE}/superadmin/reports/export?period=${period}&fmt=${fmt}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new ApiError(res.status, "No se pudo exportar el informe");
    const url = URL.createObjectURL(await res.blob());
    const a = Object.assign(document.createElement("a"), {
      href: url,
      download: `saturna-informe-${period}.${fmt}`,
    });
    a.click();
    URL.revokeObjectURL(url);
  },
  assignPickup: (pickupId: number, courierId: number) =>
    superFetch(`/superadmin/pickups/${pickupId}/assign`, {
      method: "POST",
      body: JSON.stringify({ courier_id: courierId }),
    }),
  assignDelivery: (deliveryId: number, courierId: number) =>
    superFetch(`/superadmin/deliveries/${deliveryId}/assign`, {
      method: "POST",
      body: JSON.stringify({ courier_id: courierId }),
    }),
  updateCourier: (
    courierId: number,
    body: { status: "pendiente_verificacion" | "activo" | "suspendido"; unblock?: boolean },
  ) =>
    superFetch(`/superadmin/couriers/${courierId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  togglePartner: (partnerId: number, active: boolean) =>
    superFetch(`/superadmin/partners/${partnerId}`, {
      method: "PATCH",
      body: JSON.stringify({ active }),
    }),
  createPartner: (body: {
    name: string;
    zone: string;
    address: string;
    opening_hours: string;
    phone: string;
    prices: Array<{
      weight_tier: "1-2kg" | "3-5kg" | "+5kg";
      min_price_bs: number;
      max_price_bs: number;
    }>;
  }) =>
    superFetch("/superadmin/partners", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  resolveIncident: (id: number) =>
    superFetch(`/superadmin/incidents/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ status: "resuelto" }),
    }),
  runDemo60s: () =>
    superFetch<{ ok: boolean; pasos: string[]; package_code: string; delivery_code: string }>(
      "/superadmin/demo-60s",
      { method: "POST" },
    ),
};

export interface RevenueModel {
  modo_cobro: "prepago" | "comision";
  periodo: string;
  desde_bo: string;
  hasta_bo: string;
  resumen_simple: string;
  cobros_saturna: Array<{
    concepto: string;
    monto: string;
    quien_paga: string;
    como: string;
    va_a: string;
  }>;
  dinero_que_no_es_de_saturna: Array<{
    concepto: string;
    monto: string;
    quien_paga: string;
    va_a: string;
  }>;
  ingresos_periodo: Array<{ concepto: string; monto_bs: number }>;
  ingresos_total_bs: number;
  suscripciones_activas: { basico: number; premium: number; mensual_bs: number };
  creditos_regalados: number;
  creditos_usados: number;
  creditos_usados_bs: number;
}
