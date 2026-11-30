import { api } from "../../lib/api";

export interface LogisticsFeatures {
  first_mile_pickup: boolean;
  last_mile_delivery: boolean;
  couriers: boolean;
  partner_directory: boolean;
  logistics_admin: boolean;
}

export interface PickupRow {
  id: number;
  code: string;
  status: string;
  seller_name: string;
  seller_phone: string;
  seller_type: string;
  pickup_address: string;
  pickup_zone: string;
  num_items: number;
  weight_kg: number;
  destination_center_name: string;
  courier_id: number | null;
  courier_name: string | null;
  courier_fee_bs: number;
  center_fee_bs: number;
  platform_commission_bs: number;
  total_bs: number;
  created_at: string;
  evidence_count: number;
}

export interface DeliveryRow {
  id: number;
  code: string;
  package_id: number | null;
  status: string;
  buyer_name: string;
  buyer_phone: string;
  delivery_address: string;
  delivery_zone: string;
  vehicle_type: string;
  is_night: boolean;
  courier_id: number | null;
  courier_name: string | null;
  validation_method: string;
  qr_validated_at: string | null;
  qr_validated_by_phone: string | null;
  courier_fee_bs: number;
  center_fee_bs: number;
  platform_commission_bs: number;
  total_bs: number;
  created_at: string;
  evidence_count: number;
}

export interface CourierDocRow {
  id: number;
  doc_type: string;
  media_ref: string;
  verified: boolean;
}

export interface CourierRow {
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
  notes: string;
  documents: CourierDocRow[];
}

export interface PartnerPriceRow {
  weight_tier: "1-2kg" | "3-5kg" | "+5kg";
  min_price_bs: number;
  max_price_bs: number;
}

export interface PartnerRow {
  id: number;
  name: string;
  zone: string;
  address: string;
  opening_hours: string;
  phone: string;
  active: boolean;
  notes: string;
  prices: PartnerPriceRow[];
}

export interface CommissionRow {
  id: number;
  order_kind: string;
  order_id: number | null;
  order_code: string;
  commission_bs: number;
  courier_fee_bs: number;
  center_fee_bs: number;
  created_at: string;
}

export interface IncidentRow {
  id: number;
  order_kind: string;
  order_id: number | null;
  courier_id: number | null;
  incident_type: string;
  detail: string;
  reported_by_phone: string;
  status: "abierto" | "resuelto";
  created_at: string;
}

export interface AdminLogisticsOverview {
  summary: {
    pickups_total: number;
    deliveries_total: number;
    couriers_active: number;
    couriers_pending: number;
    partners_active: number;
    sellers_total: number;
    open_incidents: number;
    total_commission_bs: number;
  };
  pickups: PickupRow[];
  deliveries: DeliveryRow[];
  couriers: CourierRow[];
  partners: PartnerRow[];
  commissions: CommissionRow[];
  incidents: IncidentRow[];
}

export interface Demo60sResult {
  ok: boolean;
  pasos: string[];
  package_code: string;
  delivery_code: string;
  delivery_id: number;
}

export const logisticsApi = {
  features: () => api.get<LogisticsFeatures>("/logistics/features"),
  overview: () => api.get<AdminLogisticsOverview>("/admin/logistics/overview"),
  assignPickup: (pickupId: number, courierId: number) =>
    api.post(`/admin/logistics/pickups/${pickupId}/assign`, { courier_id: courierId }),
  assignDelivery: (deliveryId: number, courierId: number) =>
    api.post(`/admin/logistics/deliveries/${deliveryId}/assign`, { courier_id: courierId }),
  updateCourier: (
    courierId: number,
    body: { status: "pendiente_verificacion" | "activo" | "suspendido"; notes?: string; unblock?: boolean },
  ) => api.patch(`/admin/logistics/couriers/${courierId}`, body),
  createPartner: (body: {
    name: string;
    zone: string;
    address: string;
    opening_hours: string;
    phone: string;
    notes: string;
    prices: PartnerPriceRow[];
  }) => api.post<PartnerRow>("/admin/logistics/partners", body),
  togglePartner: (partnerId: number, active: boolean) =>
    api.patch<PartnerRow>(`/admin/logistics/partners/${partnerId}`, { active }),
  createIncident: (body: {
    order_kind: "pickup" | "delivery" | "general";
    incident_type: "qr_invalido" | "pin_invalido" | "entrega_rechazada" | "paquete_perdido";
    detail: string;
  }) => api.post("/admin/logistics/incidents", body),
  resolveIncident: (incidentId: number) =>
    api.patch(`/admin/logistics/incidents/${incidentId}`, { status: "resuelto" }),
  runDemo60s: () => api.post<Demo60sResult>("/admin/logistics/demo-60s"),
};
