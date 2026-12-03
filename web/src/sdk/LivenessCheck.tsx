"use client";

/**
 * <LivenessCheck /> : the drop-in widget.
 *
 *   <LivenessCheck
 *     createSession={() => fetch("/api/session", { method: "POST" }).then(r => r.json())}
 *     onComplete={(r) => console.log(r.verdict)}
 *   />
 *
 * `createSession` must call YOUR backend, which calls ZeroSpoof's POST /v1/sessions with your secret API key and
 * hands the browser only the returned one-time client token. Never put your API key in the browser.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { LivenessSession } from "./capture";
import { explain } from "./explain";
import type { LivenessOptions, Phase, ServerUpdate, SessionInfo, StepInfo } from "./types";

export interface LivenessCheckProps {
  createSession: () => Promise<SessionInfo>;
  onComplete?: (result: ServerUpdate) => void;
  onError?: (message: string) => void;
  options?: Partial<LivenessOptions>;
  /** show live scores while the check runs (only works if the server exposes them: dev mode) */
  showDebug?: boolean;
}

const CHALLENGE_TEXT: Record<string, string> = {
  turn_left: "Slowly turn your head to YOUR LEFT",
  turn_right: "Slowly turn your head to YOUR RIGHT",
  blink_twice: "Blink twice, slowly",
};

/** What the voice says (the on-screen text is kept as is). */
const SPEAK_CHALLENGE: Record<string, string> = {
  // short on purpose: the spoken prompt must not use up the time the move is judged in
  turn_left: "Turn left",
  turn_right: "Turn right",
  blink_twice: "Blink twice",
};
const SPEAK_PHASE: Partial<Record<Phase, string>> = {
  prepare: "Look straight at the camera",
  hold: "Hold still and look straight at the camera",
  finishing: "Thank you. Analysing",
};

function speak(text: string) {
  try {
    const synth = window.speechSynthesis;
    if (!synth || !text) return;
    synth.cancel(); // never queue up old instructions
    const u = new SpeechSynthesisUtterance(text);
    u.lang = "en-US";
    u.rate = 0.95;
    synth.speak(u);
  } catch {
    /* speech is a convenience: never break the check because of it */
  }
}

const STEP_SHORT: Record<string, string> = { turn_left: "Turn left", turn_right: "Turn right", blink_twice: "Blink twice" };

const PHASE_TEXT: Record<Phase, string> = {
  idle: "",
  starting: "Starting camera...",
  prepare: "Look at the camera",
  hold: "Hold still and look straight at the camera",
  challenge: "",
  finishing: "Analysing...",
  done: "Done",
  error: "",
};

export function LivenessCheck({ createSession, onComplete, onError, options, showDebug = false }: LivenessCheckProps) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const sessionRef = useRef<LivenessSession | null>(null);
  const [consent, setConsent] = useState(false);
  const [phase, setPhase] = useState<Phase>("idle");
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [challengeType, setChallengeType] = useState<string | null>(null);
  const [face, setFace] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [update, setUpdate] = useState<ServerUpdate | null>(null);
  const [result, setResult] = useState<ServerUpdate | null>(null);
  const [voice, setVoice] = useState(true);
  const [step, setStep] = useState<StepInfo | null>(null);
  const [steps, setSteps] = useState<string[]>([]);

  useEffect(
    () => () => {
      sessionRef.current?.stop();
      try { window.speechSynthesis?.cancel(); } catch { /* ignore */ }
    },
    [],
  );

  // Speak each new instruction (phase or challenge) once.
  useEffect(() => {
    if (!voice) { try { window.speechSynthesis?.cancel(); } catch { /* ignore */ } return; }
    const kind = step?.type ?? challengeType;
    const text = phase === "challenge" && kind ? SPEAK_CHALLENGE[kind] : SPEAK_PHASE[phase];
    if (text) speak(text);
  }, [phase, challengeType, voice, step?.index]); // eslint-disable-line react-hooks/exhaustive-deps

  const start = useCallback(async () => {
    setError(null);
    setResult(null);
    setUpdate(null);
    if (voice) speak("Starting. Please allow the camera"); // inside the click, so the browser allows speech
    try {
      const info = await createSession();
      setChallengeType(info.challenge && info.challenge.type !== "sequence" ? info.challenge.type : null);
      setSteps(info.challenge?.steps ?? []);
      setStep(null);
      const s = new LivenessSession(info, videoRef.current!, {
        onPhase: (p, i) => {
          setPhase(p);
          setSecondsLeft(i.secondsLeft);
          setStep(i.step ?? null);
        },
        onUpdate: setUpdate,
        onFinal: (r) => {
          setResult(r);
          onComplete?.(r);
        },
        onFace: (found) => setFace((prev) => (prev === found ? prev : found)),
        onError: (m) => {
          setError(m);
          onError?.(m);
        },
      }, options);
      sessionRef.current = s;
      await s.start();
    } catch (e) {
      const m = e instanceof Error ? e.message : String(e);
      setPhase("error");
      setError(m);
      onError?.(m);
    }
  }, [createSession, onComplete, onError, options, voice]);

  const running = phase !== "idle" && phase !== "done" && phase !== "error";
  const kind = step?.type ?? challengeType;
  const instruction =
    phase === "challenge" && kind ? CHALLENGE_TEXT[kind] ?? "Follow the instruction" : PHASE_TEXT[phase];

  return (
    <div className="zs-widget">
      <div className="zs-stage">
        <video ref={videoRef} className="zs-video" playsInline muted />
        {!running && phase !== "done" && <div className="zs-stage-empty">{phase === "error" ? "" : "Camera preview appears here"}</div>}
        {running && (
          <div className={`zs-oval ${face ? "ok" : "bad"} ${phase === "challenge" ? "challenge" : ""}`} aria-hidden />
        )}
        {running && (
          <div className="zs-banner" role="status" aria-live="polite">
            <span>{instruction}</span>
            {(phase === "hold" || phase === "challenge" || phase === "prepare") && <b>{secondsLeft}s</b>}
          </div>
        )}
        {running && steps.length > 0 && (
          <div className="zs-steps" style={{ position: "absolute", left: 8, right: 140, top: 8, display: "flex", flexWrap: "wrap", gap: 6, zIndex: 3 }}>
            {steps.map((k, i) => {
              const done = phase === "finishing" || (phase === "challenge" && step ? i < step.index : false);
              const active = phase === "challenge" && step?.index === i;
              return (
                <span key={k} style={{ padding: "3px 8px", borderRadius: 999, fontSize: 12, background: active ? "#2563eb" : done ? "#15803d" : "rgba(0,0,0,.55)", color: "#fff", border: "1px solid rgba(255,255,255,.25)" }}>
                  {done ? "✓ " : `${i + 1}. `}{STEP_SHORT[k] ?? k}
                </span>
              );
            })}
          </div>
        )}
        {running && !face && <div className="zs-hint">Move your face into the oval</div>}
        <button
          type="button"
          className="btn zs-voice"
          style={{ position: "absolute", top: 8, right: 8, zIndex: 3 }}
          aria-pressed={voice}
          onClick={() => setVoice((v) => !v)}
        >
          {voice ? "🔊 Voice on" : "🔇 Voice off"}
        </button>
      </div>

      {phase === "idle" || phase === "error" || phase === "done" ? (
        <div className="zs-controls">
          {phase !== "done" && (
            <label className="zs-consent">
              <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
              <span>
                I agree to use my camera and microphone for identity verification. Video and audio are processed on this
                device; only derived signals (colour averages, a small greyscale face crop, audio) are sent, and none of
                it is stored after the check.
              </span>
            </label>
          )}
          {error && <p className="zs-error">{error}</p>}
          {phase !== "done" && (
            <button className="btn primary" disabled={!consent} onClick={start}>
              {phase === "error" ? "Try again" : "Start liveness check"}
            </button>
          )}
          {phase === "done" && (
            <button className="btn" onClick={() => { setPhase("idle"); setResult(null); }}>
              Run another check
            </button>
          )}
        </div>
      ) : null}

      {result && (
        <div className={`zs-result ${result.verdict}`}>
          <strong>
            {result.verdict === "pass" && "Verified: live person"}
            {result.verdict === "review" && "Needs review"}
            {result.verdict === "fail" && "Check failed"}
            {result.verdict === "pending" && "Inconclusive"}
          </strong>
          {typeof result.probability === "number" && <span> liveness probability {result.probability.toFixed(2)}</span>}
          <ResultWhy verdict={result.verdict} flags={result.flags} reasons={result.reasons} />
        </div>
      )}

      {showDebug && (update || result) && <DebugPanel u={result ?? update!} />}
    </div>
  );
}

function ResultWhy({ verdict, flags, reasons }: { verdict: ServerUpdate["verdict"]; flags: ServerUpdate["flags"]; reasons?: string[] }) {
  const ex = explain(verdict, flags, reasons);
  return (
    <div className="zs-why" style={{ marginTop: 8, fontSize: 14, lineHeight: 1.45 }}>
      <p style={{ margin: "0 0 6px" }}>{ex.headline}</p>
      {ex.items.length > 0 && (
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {ex.items.map((it, i) => (
            <li key={i}><b>{it.why}</b> {it.fix}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function DebugPanel({ u }: { u: ServerUpdate }) {
  return (
    <div className="zs-debug">
      <div className="zs-debug-head">
        <span>verdict: <b>{u.verdict}</b></span>
        {typeof u.probability === "number" && <span>p = {u.probability.toFixed(2)}</span>}
        {u.latency_ms && <span>{u.latency_ms.last} ms</span>}
      </div>
      {u.modules &&
        Object.entries(u.modules).map(([name, m]) => (
          <div key={name} className="zs-bar-row">
            <span>{name}</span>
            <div className="zs-bar"><i style={{ width: `${m.available ? m.score * 100 : 0}%` }} className={m.available ? "" : "off"} /></div>
            <em>{m.available ? m.score.toFixed(2) : "n/a"}</em>
            {!m.available && typeof m.details?.reason === "string" && (
              <small style={{ gridColumn: "1 / -1", opacity: 0.7 }}>why n/a: {m.details.reason}</small>
            )}
          </div>
        ))}
      {u.modules?.rppg?.available && u.modules.rppg.details && (
        <div className="zs-pulse">
          pulse check: {String(u.modules.rppg.details.bpm)} bpm, signal {String(u.modules.rppg.details.snr_db)} dB, brightness{" "}
          {String(u.modules.rppg.details.mean_luma)}/255 (want 80-200), used: {String(u.modules.rppg.details.segment)}
        </div>
      )}
      {Array.isArray((u.modules?.challenge?.details as { steps?: unknown })?.steps) && (
        <div className="zs-pulse">
          {((u.modules!.challenge.details as { steps: Record<string, unknown>[] }).steps).map((st, i) => (
            <div key={i}>
              move {i + 1}: {String(st.type)} {st.passed ? "OK" : "MISSED"}
              {st.max_yaw_in_direction !== undefined && ` (turned ${String(st.max_yaw_in_direction)} deg, need 14)`}
              {st.blinks !== undefined && ` (blinks seen: ${String(st.blinks)}, need 2)`}
              {typeof st.reason === "string" && ` (${st.reason})`}
            </div>
          ))}
        </div>
      )}
      {u.flags?.slice(0, 4).map((f, i) => (
        <div key={i} className={`zs-flag ${f.severity}`}>{f.message}</div>
      ))}
    </div>
  );
}

export default LivenessCheck;
