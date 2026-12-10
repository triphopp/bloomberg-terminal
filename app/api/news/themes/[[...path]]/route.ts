import { PYTHON_API as API } from "@/lib/constants";
import { NextResponse } from "next/server";

// MACRO themes (backend/routers/news_themes.py): /, /counts, /review, /run.
// /run waits on the model (tens of seconds, more on a big week), hence the long timeout.
async function proxy(req: Request, path: string[] | undefined, method: string) {
  const suffix = path?.length ? `/${path.map(encodeURIComponent).join("/")}` : "";
  const { searchParams } = new URL(req.url);
  const qs = searchParams.toString();
  const url = `${API}/api/news/themes${suffix}${qs ? `?${qs}` : ""}`;
  let body: string | undefined;
  if (method === "POST") body = (await req.text()) || undefined;
  try {
    const r = await fetch(url, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(suffix === "/run" ? 600_000 : 30_000),
    });
    const d = await r.json();
    return NextResponse.json(d, { status: r.status });
  } catch (err) {
    console.error(`[news/themes ${method} ${suffix}]`, err);
    return NextResponse.json({ error: "Backend unavailable" }, { status: 503 });
  }
}

type Ctx = { params: Promise<{ path?: string[] }> };

export async function GET(req: Request, { params }: Ctx) {
  return proxy(req, (await params).path, "GET");
}
export async function POST(req: Request, { params }: Ctx) {
  return proxy(req, (await params).path, "POST");
}
