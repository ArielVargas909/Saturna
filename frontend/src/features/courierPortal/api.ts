import { API_BASE, ApiError } from "../../lib/api";

const COURIER_KEY = "saturna.courier.token";

export const courierToken = {
  get: () => localStorage.getItem(COURIER_KEY),
  set: (t: string) => localStorage.setItem(COURIER_KEY, t),
  clear: () => localStorage.removeItem(COURIER_KEY),
};

async function courierFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = courierToken.get();
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "Sin conexión con el servidor.");
  }
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw new ApiError(res.status, typeof body?.detail === "string" ? body.detail : `Error ${res.status}`);
  }
  return body as T;
}

export interface CourierDashboard {
  repartidor: {
    id: number;
    name: string;
    phone: string;
    vehicle_type: string;
    zones: string[];
    status: string;
    avg_rating: number;
    rating_count: number;
  };
  ganancias: {
    recojos_completados_bs: number;
    entregas_completadas_bs: number;
    total_ganado_bs: number;
  };
  cobros?: { efectivo_bs: number; qr_bs: number; total_bs: number; cantidad: number };
  qr_cobro_url?: string;
  saldo?: {
    comisiones_en_efectivo_bs: number;
    cobrado_por_qr_para_repartidor_bs: number;
    liquidado_bs: number;
    deuda_bs: number;
    limite_bs: number;
    bloqueado_por_deuda: boolean;
  };
  recojos: Array<{
    id: number;
    codigo: string;
    estado: string;
    zona: string;
    destino_paqueteria: string;
    direccion_recojo: string;
    contacto_nombre: string;
    contacto_telefono: string;
    tarifa_repartidor_bs: number;
    mapa_recojo?: string;
    modo_servicio?: string;
    cobrar_vendedor_bs?: number;
    cobrar_cliente_bs?: number;
    mapa_destino?: string;
  }>;
  entregas: Array<{
    id: number;
    codigo: string;
    estado: string;
    zona: string;
    direccion_entrega: string;
    contacto_nombre: string;
    contacto_telefono: string;
    tarifa_repartidor_bs: number;
  }>;
}

export const courierPortalApi = {
  requestCode: (phone: string) =>
    courierFetch<{ ok: boolean; mensaje: string; demo_code?: string }>("/courier-portal/auth/request-code", {
      method: "POST",
      body: JSON.stringify({ phone }),
    }),
  verifyCode: (phone: string, code: string) =>
    courierFetch<{ access_token: string }>("/courier-portal/auth/verify-code", {
      method: "POST",
      body: JSON.stringify({ phone, code }),
    }),
  dashboard: () => courierFetch<CourierDashboard>("/courier-portal/dashboard"),
  paymentQR: (monto: number, concepto: string) =>
    courierFetch<{ generico: boolean; imagen: string; monto_bs: number; nota?: string }>(
      `/courier-portal/payment-qr?${new URLSearchParams({ monto: monto.toFixed(2), concepto }).toString()}`,
    ),
  scanHandover: (token: string, metodoPago: "efectivo" | "qr") =>
    courierFetch<{ ok: boolean; codigo?: string; estado?: string; mensaje?: string; mensaje_repartidor?: string }>(
      "/courier-portal/scan",
      { method: "POST", body: JSON.stringify({ token, metodo_pago: metodoPago }) },
    ),
  validateQR: (deliveryId: number, token: string) =>
    courierFetch<{ ok: boolean; mensaje: string }>("/courier-portal/deliveries/validate-qr", {
      method: "POST",
      body: JSON.stringify({ delivery_id: deliveryId, token }),
    }),
  validatePIN: (deliveryId: number, pin: string) =>
    courierFetch<{ ok: boolean; mensaje: string }>("/courier-portal/deliveries/validate-pin", {
      method: "POST",
      body: JSON.stringify({ delivery_id: deliveryId, pin }),
    }),
};
