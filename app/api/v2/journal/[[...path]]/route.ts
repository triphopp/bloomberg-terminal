import { PYTHON_API as API } from "@/lib/constants";
import { NextResponse } from "next/server";

// Trade journal (backend/routers/trade_journal.py) — PORT → ANALYTICS → DAY.
async function proxy(req: Request, path: string[] | undefined, method: string) {
  const suffix = path?.length ? `/${path.map(encodeURIComponent).join("/")}` : "";
  const { searchParams } = new URL(req.url);
  const qs = searchParams.toString();
  const url = `${API}/api/v2/journal${suffix}${qs ? `?${qs}` : ""}`;
  const body =
    method === "GET" || method === "DELETE" ? undefined : (await req.text()) || undefined;
  try {
    const r = await fetch(url, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body,
      signal: AbortSignal.timeout(60_000),
    });
    return NextResponse.json(await r.json(), { status: r.status });
  } catch (err) {
    console.error(`[v2/journal ${method} ${suffix}]`, err);
    return NextResponse.json({ error: "Backend unavailable" }, { status: 503 });
  }
}

type Ctx = { params: Promise<{ path?: string[] }> };

export async function GET(req: Request, { params }: Ctx) {
  return proxy(req, (await params).path, "GET");
}
