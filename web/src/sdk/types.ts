export type ChallengeType = "turn_left" | "turn_right" | "blink_twice";

/** What your backend returns after calling POST /v1/sessions on ZeroSpoof. */
export interface SessionInfo {
  session_id: string;
  client_token: string;
  ws_url: string;
  /** type "sequence" = several moves in order (see steps); otherwise one move */
  challenge: { type: ChallengeType | "sequence"; nonce: string; steps?: ChallengeType[] } | null;
  min_seconds: number;
  expires_in: number;
}

/** Which move of a sequence challenge is running now. */
export interface StepInfo {
  index: number;
  total: number;
  type: ChallengeType;
}

export type Phase =
  | "idle"
  | "starting"
  | "prepare"
  | "hold"
  | "challenge"
  | "finishing"
  | "done"
  | "error";

export type Verdict = "pending" | "pass" | "review" | "fail";

export interface ModuleScore {
  score: number;
  confidence: number;
  available: boolean;
  details: Record<string, unknown>;
}

export interface Flag {
  module: string;
  code: string;
  severity: "high" | "medium" | "low" | "info";
  message: string;
}

/** Messages from the server. In production the server may send only {verdict, elapsed_s}. */
export interface ServerUpdate {
  type: "update" | "final";
  verdict: Verdict;
  elapsed_s: number;
  probability?: number;
  modules?: Record<string, ModuleScore>;
  flags?: Flag[];
  reasons?: string[];
  latency_ms?: { last: number; p50: number };
}

export interface LivenessOptions {
  holdSeconds: number;
  prepareSeconds: number;
  challengeSeconds: number;
  /** seconds given to each move of a sequence challenge */
  stepSeconds: number;
  /** send microphone audio for voice anti-spoofing */
  audio: boolean;
}

export const DEFAULT_OPTIONS: LivenessOptions = {
  holdSeconds: 12, // the pulse check needs a long, still stretch
  prepareSeconds: 2,
  challengeSeconds: 4,
  stepSeconds: 5, // time for each move; the spoken prompt uses the first ~1.5 s
  audio: true,
};

export interface CaptureCallbacks {
  onPhase: (phase: Phase, info: { secondsLeft: number; challenge?: SessionInfo["challenge"]; step?: StepInfo }) => void;
  onUpdate: (u: ServerUpdate) => void;
  onFinal: (u: ServerUpdate) => void;
  onFace: (found: boolean, yaw: number) => void;
  onError: (message: string) => void;
}
