/** Shared constants — single source of truth for hard-coded values. */

/** Backend base URL. Override with PYTHON_API_URL in .env.local.
 *  Ports are deliberately off the common 3000/8000 so nothing else on the
 *  machine claims them: backend 9317, frontend 9318. */
export const PYTHON_API = process.env.PYTHON_API_URL ?? "http://localhost:9317";

/** Live-quote sidecar `ceres-stream` (Rust, backend/native/ceres_stream), port
 *  9319. Only the `/api/stream/*` proxies use it, and they fall back to
 *  PYTHON_API whenever it does not answer — the Python hub is its twin.
 *  STREAM_API_URL overrides; `off` (the launcher sets it when the sidecar is
 *  not running) skips straight to Python. */
export const STREAM_API: string | null =
  process.env.STREAM_API_URL === "off"
    ? null
    : process.env.STREAM_API_URL || "http://localhost:9319";

export const QUERY_RETRY_ONCE = 1;
