import { useEffect, useRef, useState } from "react";

type Props = {
  onTranscript: (text: string) => void; // puts the text in the chat input
  lastReply: string;                    // Genie's latest reply
  busy: boolean;                        // true while Genie is replying
};

const canSpeak = "speechSynthesis" in window;

export function VoiceControls({ onTranscript, lastReply, busy }: Props) {
  const Recognition =
    (window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition;
  const [lang, setLang] = useState<"en-IN" | "hi-IN">("en-IN");
  const [listening, setListening] = useState(false);
  const [speakOn, setSpeakOn] = useState(true);
  const [error, setError] = useState("");
  const rec = useRef<any>(null);
  const wasBusy = useRef(false);

  // Read the reply aloud once, when Genie finishes
  useEffect(() => {
    const finished = wasBusy.current && !busy;
    wasBusy.current = busy;
    if (!finished || !speakOn || !canSpeak || !lastReply) return;
    const clean = lastReply.replace(/[*_#`]/g, "").replace(/₹\s*(\d+)/g, "$1 rupees");
    const u = new SpeechSynthesisUtterance(clean);
    u.lang = /[\u0900-\u097F]/.test(clean) ? "hi-IN" : "en-IN";
    const voice = speechSynthesis.getVoices().find((v) => v.lang.replace("_", "-") === u.lang);
    if (voice) u.voice = voice;
    speechSynthesis.cancel();
    speechSynthesis.speak(u);
  }, [busy, lastReply, speakOn]);

  useEffect(() => () => {
    rec.current?.abort();
    if (canSpeak) speechSynthesis.cancel();
  }, []);

  function toggleMic() {
    if (listening) return rec.current?.stop();
    if (canSpeak) speechSynthesis.cancel(); // so the mic doesn't hear Genie
    setError("");
    const r = new Recognition();
    r.lang = lang;
    r.interimResults = true;
    r.onstart = () => setListening(true);
    r.onend = () => setListening(false);
    r.onerror = (e: any) => {
      const messages: Record<string, string> = {
        "not-allowed": "Microphone blocked. Allow it in the address bar.",
        "no-speech": "I didn't hear anything. Try again.",
        "audio-capture": "No microphone found.",
        network: "Speech service unreachable. Use Chrome or Edge, online.",
      };
      if (e.error !== "aborted") setError(messages[e.error] ?? `Voice error: ${e.error}`);
    };
    r.onresult = (e: any) =>
      onTranscript(Array.from(e.results as ArrayLike<any>).map((x) => x[0].transcript).join(""));
    rec.current = r;
    r.start();
  }

  return (
    <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
      {Recognition ? (
        <>
          <button type="button" onClick={toggleMic} disabled={busy} aria-pressed={listening}>
            {listening ? "⏹ Stop" : "🎤 Speak"}
          </button>
          <button type="button" disabled={listening}
            onClick={() => setLang(lang === "en-IN" ? "hi-IN" : "en-IN")}>
            {lang === "en-IN" ? "English" : "हिंदी"}
          </button>
        </>
      ) : (
        <small>Voice input needs Chrome or Edge.</small>
      )}
      {canSpeak && (
        <button type="button" aria-pressed={speakOn}
          onClick={() => { speechSynthesis.cancel(); setSpeakOn(!speakOn); }}>
          {speakOn ? "🔊 Voice on" : "🔇 Voice off"}
        </button>
      )}
      {error && <small role="alert">{error}</small>}
    </div>
  );
}