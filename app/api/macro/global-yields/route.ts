import { backendProxy } from "@/lib/backend-proxy";
import { PYTHON_API } from "@/lib/constants";
import { NextResponse } from "next/server";

export async function GET() {
  try {
    const res = await fetch(`${PYTHON_API}/api/macro/global-yields`, {
      cache: "no-store",
      signal: AbortSignal.timeout(35_000),
    });
    if (!res.ok)
      return NextResponse.json({ error: `Backend ${res.status}` }, { status: res.status });
    return NextResponse.json(await res.json());
  } catch (err) {
    console.error("[macro/global-yields]", err);
    return NextResponse.json({ error: "Backend unavailable" }, { status: 503 });
  }
}

export function DELETE(req: Request) {
  return backendProxy(req, "/api/macro/global-yields");
}
