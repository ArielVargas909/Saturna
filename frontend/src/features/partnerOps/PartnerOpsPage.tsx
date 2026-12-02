import { useState } from "react";
import { Scanner } from "@yudiel/react-qr-scanner";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ErrorNote, Loading } from "../../components/ui";
import { partnerOpsApi, type IntakeScanResult } from "./api";

export default function PartnerOpsPage() {
  const qc = useQueryClient();
  const [token, setToken] = useState("");
  const [cameraOpen, setCameraOpen] = useState(false);
  const [scanResult, setScanResult] = useState<IntakeScanResult | null>(null);

  const q = useQuery({
    queryKey: ["partner-ops-overview"],
    queryFn: partnerOpsApi.overview,
    refetchInterval: 15000,
  });

  const scanMut = useMutation({
    mutationFn: (raw: string) => partnerOpsApi.scanIntakeQR(raw.trim()),
    onSuccess: (res) => {
      setScanResult(res);
      setToken("");
      setCameraOpen(false);
      qc.invalidateQueries({ queryKey: ["partner-ops-overview"] });
    },
  });

  if (q.isLoading) return <Loading />;
  if (q.isError) return <ErrorNote error={q.error} />;
  const data = q.data!;

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <p className="text-xs font-bold uppercase tracking-wider text-cyan-700">Panel Operativo · Paquetería Aliada</p>
        <h1 className="text-2xl font-black text-slate-900">{data.paqueteria.name}</h1>
        <p className="text-sm text-slate-500">
          Escanea el QR de ingreso del repartidor para registrar el paquete sin captura manual y notificar automáticamente al comprador.
        </p>
      </div>

      <section className="rounded-2xl border border-cyan-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-bold text-slate-900">1. Escanear QR de ingreso a paquetería</h2>
          <button
            type="button"
            onClick={() => setCameraOpen((v) => !v)}
            className="rounded-xl bg-cyan-500 px-3.5 py-1.5 text-xs font-bold text-brand-900 hover:bg-cyan-400"
          >
            {cameraOpen ? "Cerrar cámara" : "📷 Abrir cámara QR"}
          </button>
        </div>
        {cameraOpen && (
          <div className="mt-3 max-w-sm overflow-hidden rounded-xl border border-slate-200 bg-black">
            <Scanner
              onScan={(codes) => {
                const val = codes[0]?.rawValue?.trim();
                if (val && !scanMut.isPending) scanMut.mutate(val);
              }}
              formats={["qr_code"]}
              onError={() => undefined}
              components={{ finder: true }}
              styles={{ container: { width: "100%" } }}
            />
          </div>
        )}
        <form
          className="mt-3 flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (token.trim()) scanMut.mutate(token.trim());
          }}
        >
          <input
            value={token}
            onChange={(e) => setToken(e.target.value)}
            placeholder="O pega el código ING-..."
            className="min-w-[16rem] flex-1 rounded-xl border border-slate-200 px-3.5 py-2 font-mono text-sm"
          />
          <button
            type="submit"
            disabled={scanMut.isPending}
            className="rounded-xl bg-brand-900 px-5 py-2 text-sm font-bold text-white hover:bg-brand-700"
          >
            {scanMut.isPending ? "Validando…" : "Confirmar ingreso"}
          </button>
        </form>
        <div className="mt-2">
          <ErrorNote error={scanMut.error} />
        </div>
        {scanResult && (
          <div className="mt-4 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-950">
            <p className="font-bold">{scanResult.mensaje}</p>
            <p className="mt-0.5 text-xs text-emerald-800">
              Recojo {scanResult.pickup_code} · Vendedor: {scanResult.datos_paquete.vendedor_nombre}
            </p>
            {scanResult.paquetes_creados && scanResult.paquetes_creados.length > 0 ? (
              <div className="mt-3 space-y-2">
                {scanResult.paquetes_creados.map((p) => (
                  <div key={p.package_id} className="rounded-lg border border-emerald-200 bg-white/80 p-2.5 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2 font-bold">
                      <span className="font-mono text-emerald-900">{p.package_code}</span>
                      <span className="text-[11px] font-semibold text-emerald-700">
                        Aviso WhatsApp: {p.notificacion_estado}
                      </span>
                    </div>
                    <p className="mt-1">
                      <strong>Comprador:</strong> {p.comprador_nombre} ({p.comprador_telefono})
                      {p.comprador_zona ? ` · Zona ${p.comprador_zona}` : ""}
                    </p>
                    <p>
                      <strong>Contenido:</strong> {p.contenido_declarado} ({p.peso_kg} kg)
                    </p>
                  </div>
                ))}
              </div>
            ) : (
              <div className="mt-2 grid gap-1 text-xs sm:grid-cols-2">
                <p>
                  <strong>Comprador:</strong> {scanResult.datos_paquete.comprador_nombre} (
                  {scanResult.datos_paquete.comprador_telefono})
                </p>
                <p>
                  <strong>Contenido declarado:</strong> {scanResult.datos_paquete.contenido_declarado}
                </p>
                <p>
                  <strong>Paquete:</strong> {scanResult.package_code}
                </p>
                <p>
                  <strong>Aviso WhatsApp:</strong> {scanResult.notificacion_estado}
                </p>
              </div>
            )}
          </div>
        )}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-4">
        <h2 className="mb-3 text-base font-bold text-slate-900">
          Repartidores asignados a tus paquetes ({data.repartidores_asignados.length})
        </h2>
        {data.repartidores_asignados.length === 0 ? (
          <p className="text-sm text-slate-500">Ningún repartidor asignado aún a paquetes de esta paquetería.</p>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {data.repartidores_asignados.map((c) => (
              <div key={c.id} className="rounded-xl border border-slate-100 p-3 text-xs">
                <p className="font-bold text-slate-900">{c.name}</p>
                <p className="text-slate-600">
                  Tel: {c.phone} · {c.vehicle_type}
                </p>
                <p className="mt-1 font-semibold text-amber-600">
                  ★ {c.avg_rating.toFixed(1)} ({c.rating_count} calificaciones)
                </p>
                {c.photo_ref && <p className="mt-1 truncate text-[11px] text-slate-400">Foto ref: {c.photo_ref}</p>}
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-4">
        <h2 className="mb-3 text-base font-bold text-slate-900">
          Recojos entrantes y paquetes propios ({data.paquetes_propios.length})
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b text-slate-500">
              <tr>
                <th className="py-2 pr-2">Código</th>
                <th className="py-2 pr-2">Comprador</th>
                <th className="py-2 pr-2">Contenido declarado</th>
                <th className="py-2 pr-2">Vendedor</th>
                <th className="py-2">Estado</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {data.paquetes_propios.map((p) => (
                <tr key={p.id}>
                  <td className="py-2 pr-2 font-mono font-bold">{p.code}</td>
                  <td className="py-2 pr-2">
                    {p.buyer_name} ({p.buyer_phone})
                  </td>
                  <td className="py-2 pr-2">{p.declared_content || "—"}</td>
                  <td className="py-2 pr-2">{p.sender || "—"}</td>
                  <td className="py-2 font-semibold">{p.state}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
