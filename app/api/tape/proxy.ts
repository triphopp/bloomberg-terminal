import { NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

/** GET a backend /api/tape path and pass the answer through; a FastAPI
 *  `detail` (string or {message}) becomes `error`. Files only on the backend —
 *  no outbound call — so the timeout is short. */
export async function tapeGet(
  path: string,
  params?: URLSearchParams,
  /** Answer "nothing stored yet" (backend 404 `empty`) as 200 {empty: true}: a
   *  symbol without a tape is a normal state of the panel, not a failed request. */
  emptyOk = false
): Promise<NextResponse> {
  const qs = params && [...params.keys()].length ? `?${params}` : "";
  try {
    const res = await fetch(`${PYTHON_API}${path}${qs}`, {
      signal: AbortSignal.timeout(30_000),
      cache: "no-store",
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = (body as { detail?: unknown }).detail;
      if (
        emptyOk &&
        res.status === 404 &&
        detail &&
        typeof detail === "object" &&
        (detail as { code?: unknown }).code === "empty"
      ) {
        return NextResponse.json({
          empty: true,
          reason: (detail as { message?: unknown }).message,
        });
      }
      const message =
        typeof detail === "string"
          ? detail
          : detail && typeof detail === "object" && "message" in detail
            ? String((detail as { message: unknown }).message)
            : `Backend ${res.status}`;
      return NextResponse.json({ error: message }, { status: res.status });
    }
    return NextResponse.json(body);
  } catch (e) {
    return NextResponse.json({ error: String(e) }, { status: 502 });
  }
}

export function pick(src: URLSearchParams, keys: string[]): URLSearchParams {
  const out = new URLSearchParams();
  for (const k of keys) {
    const v = src.get(k);
    if (v) out.set(k, v);
  }
  return out;
}
