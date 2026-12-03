import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ErrorNote, Field } from "../../components/ui";
import { API_BASE, ApiError } from "../../lib/api";

const ZONES = ["Centro", "Miraflores", "Sopocachi", "San Pedro", "San Jorge", "Obrajes", "Calacoto", "Achumani"];

export default function CourierApplyPage() {
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [ciNumber, setCiNumber] = useState("");
  const [vehicleType, setVehicleType] = useState<"moto" | "bici" | "scooter">("moto");
  const [zones, setZones] = useState<string[]>(["Centro", "Miraflores"]);
  const [ciRef, setCiRef] = useState("");
  const [rejapRef, setRejapRef] = useState("");
  const [vehicleRef, setVehicleRef] = useState("");
  const [accepted, setAccepted] = useState(false);
  const [submitted, setSubmitted] = useState(false);

  const toggleZone = (z: string) =>
    setZones((prev) => (prev.includes(z) ? prev.filter((x) => x !== z) : [...prev, z]));

  const submitMut = useMutation({
    mutationFn: async () => {
      const res = await fetch(`${API_BASE}/logistics/couriers/register`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          phone,
          ci_number: ciNumber,
          vehicle_type: vehicleType,
          zones: zones.length > 0 ? zones : ["Centro"],
          accepted_liability: accepted,
          ci_media_ref: ciRef || `ci-${ciNumber || phone}`,
          rejap_media_ref: rejapRef || `rejap-${phone}`,
          vehicle_media_ref: vehicleRef || `vehiculo-${vehicleType}`,
        }),
      });
      const body = await res.json().catch(() => null);
      if (!res.ok) throw new ApiError(res.status, typeof body?.detail === "string" ? body.detail : "No se pudo enviar");
      return body;
    },
    onSuccess: () => setSubmitted(true),
  });

  if (submitted) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-4">
        <div className="w-full max-w-md rounded-2xl border border-emerald-200 bg-white p-6 text-center shadow-lg">
          <p className="text-3xl">✔</p>
          <h1 className="mt-2 text-xl font-black text-slate-900">¡Postulación recibida!</h1>
          <p className="mt-2 text-sm text-slate-600">
            Tus datos quedaron en estado <strong>pendiente de revisión</strong>. Un administrador verificará tu CI,
            REJAP y vehículo y te avisaremos por WhatsApp si eres aprobado.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 px-4 py-8">
      <div className="mx-auto max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <p className="text-xs font-bold uppercase tracking-wider text-cyan-700">Saturna · La Paz, Bolivia</p>
        <h1 className="mt-1 text-2xl font-black text-slate-900">Postulación para Repartidores</h1>
        <p className="mt-1 text-xs text-slate-500">
          Completa tus datos para evaluación manual. Hasta ser aprobado no recibirás pedidos.
        </p>

        <form
          className="mt-5 space-y-3.5"
          onSubmit={(e) => {
            e.preventDefault();
            submitMut.mutate();
          }}
        >
          <ErrorNote error={submitMut.error} />

          <Field label="Nombre completo">
            <input
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
          </Field>

          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Teléfono WhatsApp">
              <input
                required
                placeholder="71234567"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
              />
            </Field>
            <Field label="Número de CI">
              <input
                required
                placeholder="1234567 LP"
                value={ciNumber}
                onChange={(e) => setCiNumber(e.target.value)}
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
              />
            </Field>
          </div>

          <Field label="Tipo de vehículo">
            <div className="grid grid-cols-3 gap-2">
              {(["moto", "bici", "scooter"] as const).map((v) => (
                <button
                  type="button"
                  key={v}
                  onClick={() => setVehicleType(v)}
                  className={`rounded-xl border py-2 text-xs font-bold capitalize ${
                    vehicleType === v
                      ? "border-cyan-500 bg-cyan-50 text-brand-900"
                      : "border-slate-200 text-slate-600"
                  }`}
                >
                  {v}
                </button>
              ))}
            </div>
          </Field>

          <Field label="Zonas donde operas en La Paz">
            <div className="flex flex-wrap gap-1.5">
              {ZONES.map((z) => (
                <button
                  type="button"
                  key={z}
                  onClick={() => toggleZone(z)}
                  className={`rounded-full px-3 py-1 text-xs font-semibold ${
                    zones.includes(z) ? "bg-brand-900 text-white" : "bg-slate-100 text-slate-600"
                  }`}
                >
                  {z}
                </button>
              ))}
            </div>
          </Field>

          <Field label="Foto de Carnet (CI) — enlace o referencia de archivo">
            <input
              required
              placeholder="Ej. foto-ci.jpg o enlace de Drive"
              value={ciRef}
              onChange={(e) => setCiRef(e.target.value)}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
          </Field>

          <Field label="Foto de certificado de antecedentes penales (REJAP)">
            <input
              required
              placeholder="Ej. foto-rejap.jpg o enlace de Drive"
              value={rejapRef}
              onChange={(e) => setRejapRef(e.target.value)}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
          </Field>

          <Field label="Foto del vehículo (moto / bici / scooter)">
            <input
              required
              placeholder="Ej. foto-vehiculo.jpg o enlace de Drive"
              value={vehicleRef}
              onChange={(e) => setVehicleRef(e.target.value)}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
          </Field>

          <label className="flex items-start gap-2 rounded-xl bg-amber-50 p-3 text-xs text-amber-950">
            <input
              type="checkbox"
              required
              checked={accepted}
              onChange={(e) => setAccepted(e.target.checked)}
              className="mt-0.5"
            />
            <span>
              Acepto explícitamente la regla de responsabilidad: si el paquete se pierde en el trayecto bajo mi
              custodia, asumo la responsabilidad correspondiente.
            </span>
          </label>

          <button
            type="submit"
            disabled={submitMut.isPending}
            className="w-full rounded-xl bg-brand-900 py-2.5 text-sm font-bold text-white hover:bg-brand-700 disabled:opacity-50"
          >
            {submitMut.isPending ? "Enviando postulación…" : "Enviar postulación"}
          </button>
        </form>
      </div>
    </div>
  );
}
