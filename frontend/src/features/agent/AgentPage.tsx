import { useMutation } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";
import { ErrorNote } from "../../components/ui";
import { api } from "../../lib/api";
import type { AgentReply } from "../../lib/types";

interface Msg {
  from: "me" | "bot";
  text: string;
  image?: string;
  location?: {
    name?: string;
    address?: string;
    maps_url?: string;
    latitude?: number | null;
    longitude?: number | null;
  };
  tools?: string[];
  mode?: "llm" | "offline";
}

export default function AgentPage() {
  const [phone, setPhone] = useState("");
  const [text, setText] = useState("");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [recording, setRecording] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const addReply = (r: AgentReply) =>
    setMsgs((m) => [
      ...m,
      { from: "bot", text: r.reply, tools: r.tools, mode: r.mode },
      ...r.outbox
        .filter((o) => o.type === "image" && o.url)
        .map((o) => ({
          from: "bot" as const,
          text: o.caption ?? "QR",
          image: o.url,
        })),
      ...r.outbox
        .filter((o) => o.type === "location")
        .map((o) => ({
          from: "bot" as const,
          text: o.name ?? "Ubicación",
          location: {
            name: o.name,
            address: o.address,
            maps_url: o.maps_url,
            latitude: o.latitude,
            longitude: o.longitude,
          },
        })),
    ]);
  const send = useMutation({
    mutationFn: (message: string) => api.post<AgentReply>("/agent/simulate", { phone, message }),
    onSuccess: addReply,
  });
  const sendAudio = useMutation({
    mutationFn: (payload: { audio_base64: string; mime_type: string }) =>
      api.post<AgentReply & { transcripcion: string }>("/agent/simulate-audio", {
        phone,
        ...payload,
      }),
    onSuccess: (r) => {
      setMsgs((m) => [...m, { from: "me", text: `🎤 ${r.transcripcion}` }]);
      addReply(r);
    },
  });
  const toggleRecording = async () => {
    if (recording) {
      recorder.current?.stop();
      setRecording(false);
      return;
    }
    if (!phone.trim()) return;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const rec = new MediaRecorder(stream);
    const chunks: Blob[] = [];
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
      const reader = new FileReader();
      reader.onloadend = () =>
        sendAudio.mutate({
          audio_base64: String(reader.result),
          mime_type: blob.type,
        });
      reader.readAsDataURL(blob);
    };
    rec.start();
    recorder.current = rec;
    setRecording(true);
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!text.trim() || !phone.trim()) return;
    setMsgs((m) => [...m, { from: "me", text }]);
    send.mutate(text);
    setText("");
  };

  return (
    <div className="mx-auto max-w-xl space-y-3">
      <h1 className="text-2xl font-bold">Agente de IA (simulador de WhatsApp)</h1>
      <p className="text-sm text-slate-600">
        Escribe o graba un audio 🎤 como si fueras un comprador o un vendedor (ej. “quiero enviar 3
        paquetes, recojan en Sopocachi…”). Para compradores usa el celular registrado en un paquete.
        Para probar el copiloto financiero (plan Premium) usa el celular del propietario. Aquí no se
        envían mensajes reales.
      </p>
      <input
        className="input"
        inputMode="tel"
        placeholder="Celular de quien escribe (ej. 71234567)"
        value={phone}
        onChange={(e) => setPhone(e.target.value)}
        aria-label="Celular"
      />
      <div className="h-96 space-y-2 overflow-y-auto rounded-xl bg-app-bg p-3">
        {msgs.length === 0 && (
          <p className="pt-8 text-center text-sm text-slate-500">
            Prueba: “¿cómo va mi paquete SAT-XXXXXX?”, “paso mañana a las 16:00”, “¿dónde están
            ubicados?” o “quiero mi QR”
          </p>
        )}
        {msgs.map((m, i) => (
          <div key={i} className={`flex ${m.from === "me" ? "justify-end" : "justify-start"}`}>
            <div
              className={`max-w-[80%] whitespace-pre-line rounded-xl px-3 py-2 text-sm shadow-sm ${m.from === "me" ? "bg-cyan-500 text-brand-900" : "bg-white text-ink"}`}
            >
              {m.image ? (
                <img src={m.image} alt={m.text} className="w-44 rounded" />
              ) : m.location ? (
                <div className="space-y-1">
                  <p className="font-semibold">📍 {m.location.name || "Ubicación"}</p>
                  {m.location.address && (
                    <p className="text-xs text-slate-600">{m.location.address}</p>
                  )}
                  {m.location.maps_url && (
                    <a
                      href={m.location.maps_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-block text-xs font-medium text-cyan-600 underline"
                    >
                      Abrir en Google Maps ↗
                    </a>
                  )}
                </div>
              ) : (
                m.text
              )}
              {m.mode && (
                <p className="mt-1 text-[10px] font-semibold text-slate-500">
                  {m.mode === "llm" ? "IA real" : "Respaldo por reglas"}
                </p>
              )}
              {m.tools && m.tools.length > 0 && (
                <p className="mt-1 text-[10px] text-slate-400">
                  herramientas: {m.tools.join(", ")}
                </p>
              )}
            </div>
          </div>
        ))}
        {(send.isPending || sendAudio.isPending) && (
          <p className="text-xs text-slate-500">
            {sendAudio.isPending ? "escuchando el audio…" : "escribiendo…"}
          </p>
        )}
      </div>
      <ErrorNote error={send.error ?? sendAudio.error} />
      <form onSubmit={submit} className="flex gap-2">
        <input
          className="input"
          placeholder="Escribe un mensaje"
          value={text}
          onChange={(e) => setText(e.target.value)}
          aria-label="Mensaje"
        />
        <button className="btn-accent" disabled={send.isPending}>
          Enviar
        </button>
        <button
          type="button"
          onClick={toggleRecording}
          disabled={sendAudio.isPending || !phone.trim()}
          className={`btn-accent ${recording ? "animate-pulse bg-red-500" : ""}`}
          aria-label={recording ? "Detener grabación" : "Grabar nota de voz"}
          title={recording ? "Detener y enviar" : "Grabar nota de voz"}
        >
          {recording ? "■" : "🎤"}
        </button>
      </form>
    </div>
  );
}
