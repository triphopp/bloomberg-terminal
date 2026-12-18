import { type NextRequest, NextResponse } from "next/server";

import { pick, tapeGet } from "../proxy";

// OPT → TAPE: one stored session in bars (signed flow by Webull side and by tick rule).
export async function GET(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const symbol = searchParams.get("symbol");
  if (!symbol || !searchParams.get("date")) {
    return NextResponse.json({ error: "symbol and date are required" }, { status: 400 });
  }
  return tapeGet(
    `/api/tape/${encodeURIComponent(symbol.toUpperCase())}/bars`,
    pick(searchParams, ["date", "bar", "source"])
  );
}
