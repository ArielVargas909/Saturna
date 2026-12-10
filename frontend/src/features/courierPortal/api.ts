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

export interface CourierOffer {
  tipo: "recojo" | "entrega";
  id: number;
  codigo: string;
  modo_servicio: string;
  zona_recojo: string;
  destino: string;
  paquetes: number;
  peso_kg: number | null;
  ganancia_bs: number;
  programado_para: string | null;
  confianza_vendedor: string | null;
  publicado: string;
}

export interface CourierOffers {
  disponibles: CourierOffer[];
  programados_proximos: CourierOffer[];
  puedo_tomar: boolean;
  motivo: string;
}

/** GPS del celular al escanear (antifraude). Si el usuario no da permiso o tarda, se escanea sin GPS. */
export function currentPosition(timeoutMs = 4000): Promise<{ lat: number; lng: number } | null> {
  if (!("geolocation" in navigator)) return Promise.resolve(null);
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve(null), timeoutMs);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        clearTimeout(timer);
        resolve({ lat: pos.coords.latitude, lng: pos.coords.longitude });
      },
      () => {
        clearTimeout(timer);
        resolve(null);
      },
      { enableHighAccuracy: true, timeout: timeoutMs, maximumAge: 60000 },
    );
  });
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
  modo_cobro?: "prepago" | "comision";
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
  scanHandover: async (token: string, metodoPago: "efectivo" | "qr") => {
    const pos = await currentPosition();
    return courierFetch<{
      ok: boolean;
      codigo?: string;
      estado?: string;
      mensaje?: string;
      mensaje_repartidor?: string;
      alerta_ubicacion?: string;
    }>("/courier-portal/scan", {
      method: "POST",
      body: JSON.stringify({ token, metodo_pago: metodoPago, ...(pos ?? {}) }),
    });
  },
  offers: () => courierFetch<CourierOffers>("/courier-portal/offers"),
  takeOffer: (tipo: "recojo" | "entrega", id: number) =>
    courierFetch<{ ok: boolean; mensaje: string; codigo: string }>(`/courier-portal/offers/${tipo}/${id}/take`, {
      method: "POST",
    }),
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
