import { PYTHON_API as API } from "@/lib/constants";
import { NextResponse } from "next/server";

// Research figures (backend/research_figures.py). JSON for the metadata, and
// `/{id}/raw` passed through as the image bytes so an <img> can point here.
async function proxy(req: Request, path: string[] | undefined, method: string) {
  const suffix = path?.length ? `/${path.map(encodeURIComponent).join("/")}` : "";
  const { searchParams } = new URL(req.url);
  const qs = searchParams.toString();
  const url = `${API}/api/v2/figures${suffix}${qs ? `?${qs}` : ""}`;
  const body = method === "GET" ? undefined : (await req.text()) || undefined;
  try {
    const r = await fetch(url, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body,
      signal: AbortSignal.timeout(60_000),
    });
    if (method === "GET" && path?.at(-1) === "raw" && r.ok) {
      return new NextResponse(r.body, {
        status: r.status,
        headers: {
          "Content-Type": r.headers.get("Content-Type") ?? "application/octet-stream",
          "Cache-Control": r.headers.get("Cache-Control") ?? "private, max-age=86400",
        },
      });
    }
    return NextResponse.json(await r.json(), { status: r.status });
  } catch (err) {
    console.error(`[v2/figures ${method} ${suffix}]`, err);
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
export async function PATCH(req: Request, { params }: Ctx) {
  return proxy(req, (await params).path, "PATCH");
}
