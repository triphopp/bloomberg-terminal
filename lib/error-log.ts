/**
 * Files an error of the page or of this server with the backend's own, in
 * `logs/errors.jsonl` (`backend/error_log.py`; read it with
 * `python backend/scripts/error_report.py`). Server side only.
 */
import { PYTHON_API } from "./constants.ts";

export interface AppError {
  /** crash (a panel) · error · rejection · boot · server */
  kind: string;
  message: string;
  where?: string;
  name?: string;
  stack?: string;
  view?: string;
  build?: string;
}

const LIMITS: Record<keyof AppError, number> = {
  kind: 20,
  message: 400,
  where: 80,
  name: 40,
  stack: 6000,
  view: 60,
  build: 60,
};

/** Only the known fields, as text, each cut to its limit. Null when it says nothing. */
export function cleanError(raw: unknown): AppError | null {
  if (!raw || typeof raw !== "object") return null;
  const from = raw as Record<string, unknown>;
  const out: Partial<AppError> = {};
  for (const key of Object.keys(LIMITS) as (keyof AppError)[]) {
    const value = from[key];
    if (typeof value === "string" && value) out[key] = value.slice(0, LIMITS[key]);
  }
  return out.message ? { kind: "error", ...out, message: out.message } : null;
}

/** Never throws: with the backend down the line in `logs/frontend.log` is what is left. */
export async function fileError(e: AppError): Promise<void> {
  try {
    await fetch(`${PYTHON_API}/api/health/client-error`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(e),
      signal: AbortSignal.timeout(3000),
    });
  } catch {
    /* said in frontend.log already */
  }
}
