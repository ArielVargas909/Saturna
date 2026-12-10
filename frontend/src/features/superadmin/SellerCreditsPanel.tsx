import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ErrorNote } from "../../components/ui";
import { superAdminApi } from "./api";

// Cobro prepago: el vendedor paga un paquete de créditos con el QR de Saturna y manda el comprobante por WhatsApp.
// Aquí la central lo verifica y carga los créditos (1 crédito = 1 paquete). El vendedor recibe un aviso.
const MOTIVO: Record<string, string> = {
  bienvenida: "🎁 regalo",
  compra: "💳 compra",
  consumo: "📦 usado en",
  devolucion: "↩️ devuelto",
  ajuste: "✏️ ajuste",
};

export default function SellerCreditsPanel() {
  const qc = useQueryClient();
  const [pick, setPick] = useState<Record<number, string>>({});
  const q = useQuery({
    queryKey: ["seller-credits"],
    queryFn: superAdminApi.sellerCredits,
    refetchInterval: 30000,
  });
  const add = useMutation({
    mutationFn: ({ id, creditos, monto }: { id: number; creditos: number; monto: number }) =>
      superAdminApi.addSellerCredits(id, creditos, monto, "Compra verificada por la central"),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["seller-credits"] }),
  });
  if (q.data?.modo_cobro === "comision") return null;
  const packs = q.data?.paquetes ?? [];
  const rows = q.data?.vendedores ?? [];

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-4 text-sm">
      <p className="text-xs text-slate-500">
        Créditos de vendedores (prepago) · paquetes a la venta:{" "}
        {packs.map((p) => `${p.creditos} envíos Bs ${p.precio_bs.toFixed(0)}`).join(" · ")}
      </p>
      <ErrorNote error={q.error || add.error} />
      {rows.length === 0 ? (
        <p className="mt-2 text-xs text-slate-500">Aún no hay vendedores.</p>
      ) : (
        <div className="mt-2 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b text-slate-500">
              <tr>
                <th className="py-1.5 pr-2">Vendedor</th>
                <th className="py-1.5 pr-2">Saldo</th>
                <th className="py-1.5 pr-2">Regalo / comprados / usados</th>
                <th className="py-1.5 pr-2">Pagado</th>
                <th className="py-1.5 pr-2">Cargar compra pagada</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const sel = Number(pick[r.seller_id] ?? 0);
                const pack = packs[sel];
                return (
                  <tr key={r.seller_id} className="border-b border-slate-100">
                    <td className="py-1.5 pr-2">
                      {r.nombre} <span className="text-slate-400">{r.telefono}</span>
                      {(r.movimientos?.length ?? 0) > 0 && (
                        <details className="mt-0.5 text-[11px] text-slate-500">
                          <summary className="cursor-pointer">Movimientos</summary>
                          {r.movimientos!.map((m, i) => (
                            <p key={i}>
                              {m.fecha} · {MOTIVO[m.motivo] ?? m.motivo}{" "}
                              {m.creditos > 0 ? `+${m.creditos}` : m.creditos}
                              {m.pedido ? ` · ${m.pedido}` : ""}
                            </p>
                          ))}
                        </details>
                      )}
                    </td>
                    <td
                      className={`py-1.5 pr-2 font-bold ${r.creditos <= 2 ? "text-rose-600" : ""}`}
                    >
                      {r.creditos}
                    </td>
                    <td className="py-1.5 pr-2">
                      {r.regalo ?? 0} / {r.comprados ?? 0} / {r.usados ?? 0}
                    </td>
                    <td className="py-1.5 pr-2">Bs {r.comprado_bs.toFixed(2)}</td>
                    <td className="flex gap-1.5 py-1.5 pr-2">
                      <select
                        className="rounded border px-1.5 py-1"
                        value={sel}
                        onChange={(e) => setPick((s) => ({ ...s, [r.seller_id]: e.target.value }))}
                      >
                        {packs.map((p, i) => (
                          <option key={p.creditos} value={i}>
                            {p.creditos} por Bs {p.precio_bs.toFixed(0)}
                          </option>
                        ))}
                      </select>
                      <button
                        disabled={!pack || add.isPending}
                        onClick={() =>
                          pack &&
                          add.mutate({
                            id: r.seller_id,
                            creditos: pack.creditos,
                            monto: pack.precio_bs,
                          })
                        }
                        className="rounded bg-brand-900 px-2 py-1 font-bold text-white"
                      >
                        Cargar
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
