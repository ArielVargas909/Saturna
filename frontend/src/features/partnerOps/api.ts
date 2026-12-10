import { api } from "../../lib/api";

export interface PartnerOpsOverview {
  paqueteria: { id: number; name: string; zone: string };
  paquetes_propios: Array<{
    id: number;
    code: string;
    state: string;
    buyer_name: string;
    buyer_phone: string;
    sender: string;
    declared_content: string;
    received_at: string;
    shelf_location?: string;
    custody_deadline: string;
  }>;
  recojos_entrantes: Array<{
    id: number;
    code: string;
    status: string;
    buyer_name: string;
    buyer_phone: string;
    declared_content: string;
    weight_kg: number;
    num_items: number;
    seller_name: string;
    intake_qr_validated: boolean;
    courier_name: string | null;
  }>;
  entregas_salientes: Array<{
    id: number;
    code: string;
    status: string;
    buyer_name: string;
    delivery_zone: string;
    courier_name: string | null;
    validation_method: string;
  }>;
  repartidores_asignados: Array<{
    id: number;
    name: string;
    phone: string;
    vehicle_type: string;
    photo_ref: string;
    avg_rating: number;
    rating_count: number;
  }>;
}

export interface IntakeScanResult {
  ok: boolean;
  mensaje: string;
  pickup_code: string;
  package_code: string;
  notificacion_estado: string;
  paquetes_creados?: Array<{
    package_id: number;
    package_code: string;
    comprador_nombre: string;
    comprador_telefono: string;
    comprador_zona: string;
    contenido_declarado: string;
    peso_kg: number;
    cobro_destino: boolean;
    monto_cobro_destino_bs: number;
    notificacion_estado: string;
  }>;
  datos_paquete: {
    comprador_nombre: string;
    comprador_telefono: string;
    comprador_zona: string;
    contenido_declarado: string;
    peso_kg: number;
    cantidad_articulos: number;
    vendedor_nombre: string;
    cobro_destino: boolean;
    monto_cobro_destino_bs: number;
  };
}

export interface IntakeIssueResult {
  ok: boolean;
  token: string;
  qr_data_uri: string;
  pickup_id: number | null;
  codigo: string;
  paqueteria: string;
  vence: string;
  vence_minutos: number;
  mensaje: string;
}

export const partnerOpsApi = {
  issueIntakeQR: (pickupId?: number) =>
    api.post<IntakeIssueResult>("/partner-ops/intake-qr/issue", { pickup_id: pickupId ?? null }),
  overview: () => api.get<PartnerOpsOverview>("/partner-ops/overview"),
  scanIntakeQR: (token: string) => api.post<IntakeScanResult>("/partner-ops/intake-qr/scan", { token }),
};
