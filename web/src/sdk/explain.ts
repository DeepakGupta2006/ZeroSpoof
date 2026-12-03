import type { Flag, Verdict } from "./types";

/** Plain-English explanation of a flag code: what it means and what the user can do. */
const KNOWN: Record<string, { why: string; fix: string }> = {
  challenge_failed: { why: "The requested move (head turn or blink) was not detected.", fix: "Turn your head clearly (about 30 degrees) or blink twice slowly, then come back to centre." },
  challenge_skipped: { why: "The head-turn / blink steps were not completed or not reported.", fix: "Run the check again and follow every on-screen step until it says Analysing." },
  no_pulse: { why: "No reliable heartbeat signal was found in your face colour.", fix: "Face a window or lamp, keep your face still during the hold step, and avoid backlight." },
  incoherent_pulse: { why: "The pulse signal differed between forehead and cheeks, which can happen with a face swap.", fix: "Retry in even light without moving. If it repeats, a person should review it." },
  poor_lighting: { why: "The picture was too dark or too bright for the pulse check.", fix: "Aim for even, moderate light on your face (not a screen glow from behind)." },
  moire_pattern: { why: "Screen-like interference patterns were seen, which happens when a screen is filmed.", fix: "Use the live camera on your own face, not a photo or video on a screen." },
  screen_glare: { why: "Glare typical of a phone or monitor was seen.", fix: "Remove reflections and bright light sources in front of the camera." },
  flat_surface: { why: "The face looked flat, like a photo or a screen.", fix: "Use your real face in front of the camera." },
  frozen_frames: { why: "Video frames repeated or froze.", fix: "Close other apps using the camera and retry." },
  looped_video: { why: "The video appears to repeat in a loop.", fix: "Use a live camera feed." },
  virtual_camera: { why: "A virtual camera (for example OBS) is feeding the video.", fix: "Close virtual camera software and choose your real webcam." },
  virtual_camera_possible: { why: "The camera name looks like virtual camera software.", fix: "Choose your real webcam in the browser's camera settings." },
  virtual_camera_installed: { why: "Virtual camera software is installed on this device.", fix: "This alone is informational; make sure the real webcam is selected." },
  camera_label_missing: { why: "The browser did not give a camera name.", fix: "Allow camera permission and retry." },
  too_regular_timing: { why: "Frame timing was unnaturally regular.", fix: "Use a normal webcam, not a scripted source." },
  replayed_telemetry: { why: "This exact recording was already submitted in another session.", fix: "Run a new live check; recorded sessions cannot be reused." },
  synthetic_voice: { why: "The audio looks like it may be synthetic.", fix: "Speak in your own voice near the microphone in a quiet room." },
  api_tampering: { why: "Browser functions looked modified.", fix: "Use a normal, unmodified browser." },
  automation: { why: "The browser looks automated.", fix: "Use a normal browser window controlled by a person." },
};

export interface Explanation { headline: string; items: { why: string; fix: string }[] }

export function explain(verdict: Verdict, flags: Flag[] | undefined, reasons?: string[]): Explanation {
  // The server says so when ZS_DEMO_RELAX made it ignore an inconclusive pulse. Never present that as a clean pass.
  const demo = verdict === "pass" && (reasons ?? []).some((r) => r.includes("DEMO MODE"));
  if (demo) {
    return {
      headline: "Passed in DEMO MODE. The moves and screen checks were good, but your pulse could not be confirmed and was ignored.",
      items: [{ why: "A strict setup (without the demo switch) would not pass this without a pulse.", fix: "For a real pulse reading: even daylight or a steady lamp, face close to the camera, hold completely still for the 12 s hold step. Flickering LED or tube lights spoil the signal." }],
    };
  }
  const headline =
    verdict === "pass" ? "Everything looked like a live person." :
    verdict === "fail" ? "Strong signs of a spoof or a failed challenge." :
    verdict === "review" ? "Not enough evidence to pass automatically; a human review or a retry is suggested." :
    "The check ended before a decision could be made.";
  const seen = new Set<string>();
  const items: { why: string; fix: string }[] = [];
  for (const f of flags ?? []) {
    if (f.severity === "info" && verdict === "pass") continue;
    const k = KNOWN[f.code];
    if (k && !seen.has(f.code)) { seen.add(f.code); items.push(k); }
  }
  if (!items.length && (verdict === "review" || verdict === "fail")) {
    items.push({ why: "Details are hidden in production mode.", fix: "Retry in good, even light, hold still, and follow the on-screen move. Your backend receives the full reasons." });
  }
  return { headline, items: items.slice(0, 4) };
}
