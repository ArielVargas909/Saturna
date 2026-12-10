import { useState } from "react";
import { Scanner } from "@yudiel/react-qr-scanner";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { ErrorNote, Field, Loading } from "../../components/ui";
import { courierPortalApi, courierToken } from "./api";

export default function CourierPortalPage() {
  const qc = useQueryClient();
  const [authed, setAuthed] = useState(() => Boolean(courierToken.get()));
  const [params] = useSearchParams();
  // El enlace que manda el bot trae ?tel=7xxxxxxx para que el repartidor solo pida su código
  const [phone, setPhone] = useState(() => (params.get("tel") ?? "").replace(/\D/g, "").slice(-8));
  const [code, setCode] = useState("");
  const [step, setStep] = useState<"phone" | "code">("phone");
  const [hint, setHint] = useState("");
  const [qrInputs, setQrInputs] = useState<Record<number, string>>({});
  const [scanDeliveryId, setScanDeliveryId] = useState<number | null>(null);
  const [intakeQrModal, setIntakeQrModal] = useState<{
    codigo: string;
    destino_paqueteria: string;
    token: string;
    qr_data_uri: string;
    vence: string;
  } | null>(null);

  const reqMut = useMutation({
    mutationFn: () => courierPortalApi.requestCode(phone),
    onSuccess: (res) => {
      setStep("code");
      setHint(res.demo_code ? `${res.mensaje} (Demo: ${res.demo_code})` : res.mensaje);
    },
  });

  const verMut = useMutation({
    mutationFn: () => courierPortalApi.verifyCode(phone, code),
    onSuccess: (res) => {
      courierToken.set(res.access_token);
      setAuthed(true);
    },
  });

  const dashQ = useQuery({
    queryKey: ["courier-dashboard"],
    queryFn: courierPortalApi.dashboard,
    enabled: authed,
    refetchInterval: 15000,
  });

  const qrMut = useMutation({
    mutationFn: ({ id, val }: { id: number; val: string }) =>
      /^\d{6}$/.test(val.trim()) ? courierPortalApi.validatePIN(id, val.trim()) : courierPortalApi.validateQR(id, val.trim()),
    onSuccess: () => {
      setScanDeliveryId(null);
      qc.invalidateQueries({ queryKey: ["courier-dashboard"] });
    },
  });

  const intakeQrMut = useMutation({
    mutationFn: (pickupId: number) => courierPortalApi.getIntakeQR(pickupId),
    onSuccess: (res) => setIntakeQrModal(res),
  });

  if (!authed) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-100 p-4">
        <div className="w-full max-w-sm rounded-2xl bg-white p-6 shadow-xl">
          <p className="text-xs font-bold uppercase text-cyan-600">Portal Repartidor Saturna</p>
          <h1 className="mt-1 text-xl font-black text-slate-900">Acceso rápido por WhatsApp</h1>
          <ErrorNote error={reqMut.error || verMut.error} />
          {hint && <p className="mt-2 rounded-lg bg-sky-50 p-2 text-xs text-sky-900">{hint}</p>}

          {step === "phone" ? (
            <form
              className="mt-4 space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                reqMut.mutate();
              }}
            >
              <Field label="Tu teléfono registrado">
                <input
                  required
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="79990001"
                  className="w-full rounded-xl border px-3 py-2 text-sm"
                />
              </Field>
              <button type="submit" className="w-full rounded-xl bg-brand-900 py-2.5 text-sm font-bold text-white">
                Enviar código por WhatsApp
              </button>
            </form>
          ) : (
            <form
              className="mt-4 space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                verMut.mutate();
              }}
            >
              <Field label="Código de 6 dígitos">
                <input
                  required
                  maxLength={6}
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  className="w-full rounded-xl border px-3 py-2 font-mono text-sm tracking-widest"
                />
              </Field>
              <button type="submit" className="w-full rounded-xl bg-cyan-500 py-2.5 text-sm font-bold text-brand-900">
                Ingresar
              </button>
            </form>
          )}
        </div>
      </div>
    );
  }

  if (dashQ.isLoading) return <Loading />;
  if (dashQ.isError) return <ErrorNote error={dashQ.error} />;
  const data = dashQ.data!;

  return (
    <div className="min-h-screen bg-slate-50 p-4">
      <div className="mx-auto max-w-xl space-y-5">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-xl font-black text-slate-900">{data.repartidor.name}</h1>
            <p className="text-xs text-slate-500">
              {data.repartidor.vehicle_type} · ★ {data.repartidor.avg_rating.toFixed(1)} · {data.repartidor.status}
            </p>
          </div>
          <button
            onClick={() => {
              courierToken.clear();
              setAuthed(false);
            }}
            className="rounded-lg bg-slate-200 px-3 py-1.5 text-xs font-bold text-slate-700"
          >
            Salir
          </button>
        </div>

        <div className="rounded-2xl bg-brand-900 p-4 text-white">
          <p className="text-xs text-slate-300">Mis ganancias completadas</p>
          <p className="mt-1 text-2xl font-black">Bs {data.ganancias.total_ganado_bs.toFixed(2)}</p>
          <p className="text-[11px] text-slate-300">
            Recojos: Bs {data.ganancias.recojos_completados_bs.toFixed(2)} · Entregas: Bs{" "}
            {data.ganancias.entregas_completadas_bs.toFixed(2)}
          </p>
        </div>

        <ErrorNote error={qrMut.error || intakeQrMut.error} />

        {intakeQrModal && (
          <div className="rounded-2xl border-2 border-cyan-500 bg-white p-4 text-center shadow-md">
            <div className="flex items-center justify-between text-xs font-bold text-slate-700">
              <span>QR de ingreso · {intakeQrModal.codigo}</span>
              <button onClick={() => setIntakeQrModal(null)} className="text-slate-500 underline">
                Cerrar
              </button>
            </div>
            <p className="mt-1 text-xs text-slate-500">
              Muéstrale este QR al encargado de <strong>{intakeQrModal.destino_paqueteria}</strong>
            </p>
            <img
              src={intakeQrModal.qr_data_uri}
              alt={`QR ingreso ${intakeQrModal.codigo}`}
              className="mx-auto my-3 h-52 w-52 rounded-lg border"
            />
            <p className="break-all font-mono text-[11px] text-slate-600">{intakeQrModal.token}</p>
            <p className="mt-1 text-[11px] text-slate-400">Uso único · Vence {intakeQrModal.vence}</p>
          </div>
        )}

        <section className="space-y-2.5">
          <h2 className="text-sm font-bold text-slate-900">Mis entregas asignadas ({data.entregas.length})</h2>
          {data.entregas.map((d) => (
            <div key={d.id} className="rounded-2xl border bg-white p-4 text-xs shadow-sm">
              <div className="flex justify-between font-bold">
                <span>
                  {d.codigo} · {d.estado}
                </span>
                <span className="text-emerald-700">Pago: Bs {d.tarifa_repartidor_bs.toFixed(2)}</span>
              </div>
              <p className="mt-1 text-slate-600">
                Dirección: {d.direccion_entrega} ({d.zona})
              </p>
              <p className="text-slate-600">
                Contacto: {d.contacto_nombre} · {d.contacto_telefono}
              </p>
              {d.estado !== "entregado" && (
                <div className="mt-3 space-y-2">
                  {scanDeliveryId === d.id && (
                    <div className="overflow-hidden rounded-xl border bg-black">
                      <Scanner
                        onScan={(codes) => {
                          const val = codes[0]?.rawValue?.trim();
                          if (val && !qrMut.isPending) qrMut.mutate({ id: d.id, val });
                        }}
                        formats={["qr_code"]}
                        onError={() => undefined}
                        components={{ finder: true }}
                        styles={{ container: { width: "100%" } }}
                      />
                    </div>
                  )}
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => setScanDeliveryId((cur) => (cur === d.id ? null : d.id))}
                      className="rounded-lg bg-cyan-500 px-2.5 py-1.5 font-bold text-brand-900"
                    >
                      {scanDeliveryId === d.id ? "Cerrar" : "📷 QR"}
                    </button>
                    <input
                      value={qrInputs[d.id] ?? ""}
                      onChange={(e) => setQrInputs((s) => ({ ...s, [d.id]: e.target.value }))}
                      placeholder="Código QR o PIN 6 dígitos"
                      className="flex-1 rounded-lg border px-2.5 py-1.5 font-mono text-xs"
                    />
                    <button
                      onClick={() => qrMut.mutate({ id: d.id, val: qrInputs[d.id] ?? "" })}
                      className="rounded-lg bg-emerald-600 px-3 py-1.5 font-bold text-white"
                    >
                      Validar
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))}
        </section>

        <section className="space-y-2.5">
          <h2 className="text-sm font-bold text-slate-900">Mis recojos asignados ({data.recojos.length})</h2>
          {data.recojos.map((p) => (
            <div key={p.id} className="rounded-2xl border bg-white p-4 text-xs shadow-sm">
              <div className="flex justify-between font-bold">
                <span>
                  {p.codigo} · {p.estado}
                </span>
                <span className="text-emerald-700">Pago: Bs {p.tarifa_repartidor_bs.toFixed(2)}</span>
              </div>
              <p className="mt-1 text-slate-600">
                Recoger en: {p.direccion_recojo} ({p.zona}) → {p.destino_paqueteria}
              </p>
              <p className="text-slate-600">
                Vendedor: {p.contacto_nombre} · {p.contacto_telefono}
              </p>
              {["repartidor_asignado", "recogido", "en_transito_a_paqueteria"].includes(p.estado) && (
                <button
                  type="button"
                  onClick={() => intakeQrMut.mutate(p.id)}
                  disabled={intakeQrMut.isPending}
                  className="mt-3 w-full rounded-lg bg-brand-900 py-2 font-bold text-white hover:bg-brand-700"
                >
                  Mostrar QR de ingreso a paquetería
                </button>
              )}
            </div>
          ))}
        </section>
      </div>
    </div>
  );
}
