import { useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ErrorNote, Field } from "../../components/ui";
import { API_BASE, ApiError } from "../../lib/api";

const PRESET_ZONES = [
  "Centro",
  "Miraflores",
  "Sopocachi",
  "San Pedro",
  "San Jorge",
  "Obrajes",
  "Calacoto",
  "Achumani",
];

function compressImageToDataUrl(file: File, maxDim = 1024, quality = 0.72): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("No se pudo leer la imagen seleccionada."));
    reader.onload = () => {
      const src = String(reader.result || "");
      const img = new Image();
      img.onerror = () => reject(new Error("Archivo de imagen inválido."));
      img.onload = () => {
        let { width, height } = img;
        if (width > maxDim || height > maxDim) {
          const ratio = Math.min(maxDim / width, maxDim / height);
          width = Math.max(1, Math.round(width * ratio));
          height = Math.max(1, Math.round(height * ratio));
        }
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext("2d");
        if (!ctx) {
          resolve(src);
          return;
        }
        ctx.drawImage(img, 0, 0, width, height);
        resolve(canvas.toDataURL("image/jpeg", quality));
      };
      img.src = src;
    };
    reader.readAsDataURL(file);
  });
}

function PhotoPicker({
  label,
  hint,
  value,
  onChange,
}: {
  label: string;
  hint?: string;
  value: string;
  onChange: (dataUrl: string) => void;
}) {
  const cameraRef = useRef<HTMLInputElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const handleFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      setErr("Selecciona una imagen válida (JPG, PNG o foto de cámara).");
      return;
    }
    setBusy(true);
    setErr("");
    try {
      const compressed = await compressImageToDataUrl(file);
      onChange(compressed);
    } catch (error) {
      setErr(error instanceof Error ? error.message : "Error al procesar la foto.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-sm font-semibold text-slate-800">{label}</p>
          {hint && <p className="text-[11px] text-slate-500">{hint}</p>}
        </div>
        {value && (
          <button
            type="button"
            onClick={() => onChange("")}
            className="text-xs font-semibold text-rose-600 hover:underline"
          >
            Quitar
          </button>
        )}
      </div>

      <input
        ref={cameraRef}
        type="file"
        accept="image/*"
        capture="environment"
        onChange={handleFile}
        className="hidden"
      />
      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        onChange={handleFile}
        className="hidden"
      />

      <div className="mt-2.5 flex flex-wrap gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={() => cameraRef.current?.click()}
          className="rounded-lg bg-brand-900 px-3 py-1.5 text-xs font-bold text-white hover:bg-brand-700 disabled:opacity-50"
        >
          📷 Tomar foto
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => fileRef.current?.click()}
          className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-50"
        >
          📁 Subir desde equipo / galería
        </button>
        {busy && <span className="self-center text-xs text-slate-500">Procesando foto…</span>}
      </div>

      {err && <p className="mt-2 text-xs text-rose-600">{err}</p>}

      {value && (
        <div className="mt-3 flex items-center gap-3 rounded-lg border border-emerald-200 bg-white p-2">
          <img src={value} alt={label} className="h-16 w-24 rounded object-cover" />
          <p className="text-xs font-semibold text-emerald-700">✔ Foto lista para enviar</p>
        </div>
      )}
    </div>
  );
}

export default function CourierApplyPage() {
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [ciNumber, setCiNumber] = useState("");
  const [vehicleType, setVehicleType] = useState<"moto" | "bici" | "scooter">("moto");
  const [zones, setZones] = useState<string[]>(["Centro", "Miraflores"]);
  const [customZoneInput, setCustomZoneInput] = useState("");
  const [ciFront, setCiFront] = useState("");
  const [ciBack, setCiBack] = useState("");
  const [rejapPhoto, setRejapPhoto] = useState("");
  const [vehiclePhoto, setVehiclePhoto] = useState("");
  const [accepted, setAccepted] = useState(false);
  const [validationErr, setValidationErr] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const toggleZone = (z: string) =>
    setZones((prev) => (prev.includes(z) ? prev.filter((x) => x !== z) : [...prev, z]));

  const addCustomZones = () => {
    const parts = customZoneInput
      .split(/[,;/]+/)
      .map((x) => x.trim())
      .filter(Boolean);
    if (parts.length === 0) return;
    setZones((prev) => {
      const next = [...prev];
      for (const p of parts) {
        if (!next.some((existing) => existing.toLowerCase() === p.toLowerCase())) {
          next.push(p);
        }
      }
      return next;
    });
    setCustomZoneInput("");
  };

  const finalZonesList = () => {
    const extra = customZoneInput
      .split(/[,;/]+/)
      .map((x) => x.trim())
      .filter(Boolean);
    const merged = [...zones];
    for (const p of extra) {
      if (!merged.some((existing) => existing.toLowerCase() === p.toLowerCase())) {
        merged.push(p);
      }
    }
    return merged.length > 0 ? merged : ["Centro"];
  };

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
          zones: finalZonesList(),
          accepted_liability: accepted,
          ci_front_media_ref: ciFront,
          ci_back_media_ref: ciBack,
          rejap_media_ref: rejapPhoto,
          vehicle_media_ref: vehiclePhoto,
        }),
      });
      const body = await res.json().catch(() => null);
      if (!res.ok) throw new ApiError(res.status, typeof body?.detail === "string" ? body.detail : "No se pudo enviar");
      return body;
    },
    onSuccess: () => setSubmitted(true),
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!ciFront) {
      setValidationErr("Sube o toma la foto del ANVERSO (frente) de tu Carnet de Identidad.");
      return;
    }
    if (!ciBack) {
      setValidationErr("Sube o toma la foto del REVERSO (atrás) de tu Carnet de Identidad.");
      return;
    }
    if (!rejapPhoto) {
      setValidationErr("Sube o toma la foto de tu certificado REJAP.");
      return;
    }
    if (!vehiclePhoto) {
      setValidationErr("Sube o toma una foto de tu vehículo.");
      return;
    }
    setValidationErr("");
    submitMut.mutate();
  };

  if (submitted) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-4">
        <div className="w-full max-w-md rounded-2xl border border-emerald-200 bg-white p-6 text-center shadow-lg">
          <p className="text-3xl">✔</p>
          <h1 className="mt-2 text-xl font-black text-slate-900">¡Postulación recibida!</h1>
          <p className="mt-2 text-sm text-slate-600">
            Tus datos y fotos (CI anverso/reverso, REJAP y vehículo) quedaron en estado{" "}
            <strong>pendiente de revisión</strong>. Te avisaremos por WhatsApp cuando seas aprobado.
          </p>
        </div>
      </div>
    );
  }

  const customSelected = zones.filter((z) => !PRESET_ZONES.includes(z));

  return (
    <div className="min-h-screen bg-slate-50 px-4 py-8">
      <div className="mx-auto max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <p className="text-xs font-bold uppercase tracking-wider text-cyan-700">Saturna · La Paz, Bolivia</p>
        <h1 className="mt-1 text-2xl font-black text-slate-900">Postulación para Repartidores</h1>
        <p className="mt-1 text-xs text-slate-500">
          Completa tus datos y sube o toma las fotos directamente con tu cámara. La aprobación es manual.
        </p>

        <form className="mt-5 space-y-4" onSubmit={handleSubmit}>
          <ErrorNote error={validationErr || submitMut.error} />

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

          <Field label="Zonas y rutas donde operas">
            <div className="flex flex-wrap gap-1.5">
              {PRESET_ZONES.map((z) => (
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
              {customSelected.map((z) => (
                <button
                  type="button"
                  key={z}
                  onClick={() => toggleZone(z)}
                  className="rounded-full bg-cyan-600 px-3 py-1 text-xs font-semibold text-white"
                  title="Toca para quitar"
                >
                  {z} ×
                </button>
              ))}
            </div>
            <div className="mt-2.5 flex gap-2">
              <input
                type="text"
                placeholder="Otras rutas o zonas (ej. Villa Fátima, Cota Cota, El Alto)"
                value={customZoneInput}
                onChange={(e) => setCustomZoneInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addCustomZones();
                  }
                }}
                className="flex-1 rounded-xl border border-slate-200 px-3 py-1.5 text-xs"
              />
              <button
                type="button"
                onClick={addCustomZones}
                className="rounded-xl bg-cyan-500 px-3 py-1.5 text-xs font-bold text-brand-900 hover:bg-cyan-400"
              >
                + Agregar
              </button>
            </div>
          </Field>

          <PhotoPicker
            label="1. Carnet de Identidad — Anverso (frente)"
            hint="Asegúrate de que se lea tu nombre y foto con claridad."
            value={ciFront}
            onChange={setCiFront}
          />

          <PhotoPicker
            label="2. Carnet de Identidad — Reverso (atrás)"
            hint="Foto clara de la parte trasera de tu carnet."
            value={ciBack}
            onChange={setCiBack}
          />

          <PhotoPicker
            label="3. Certificado de Antecedentes Penales (REJAP)"
            hint="Foto legible o imagen descargada del certificado."
            value={rejapPhoto}
            onChange={setRejapPhoto}
          />

          <PhotoPicker
            label="4. Foto de tu vehículo (moto, bici o scooter)"
            hint="Foto donde se vea claramente el vehículo con el que trabajarás."
            value={vehiclePhoto}
            onChange={setVehiclePhoto}
          />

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
            {submitMut.isPending ? "Enviando postulación y fotos…" : "Enviar postulación"}
          </button>
        </form>
      </div>
    </div>
  );
}
