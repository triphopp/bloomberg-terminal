import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API as BACKEND } from "@/lib/constants";

export async function GET(req: NextRequest) {
  const { searchParams } = req.nextUrl;
  const params = new URLSearchParams();
  for (const k of ["start_period", "end_period", "raw"]) {
    const v = searchParams.get(k);
    if (v) params.set(k, v);
  }

  const res = await fetch(`${BACKEND}/api/bot/auctions?${params}`, {
    next: { revalidate: 3600 },
  });
  const data = await res.json();
  return NextResponse.json(data, { status: res.status });
}

export async function DELETE() {
  const res = await fetch(`${BACKEND}/api/bot/cache`, { method: "DELETE" });
  const data = await res.json();
  return NextResponse.json(data, { status: res.status });
}
