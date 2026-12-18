import { type NextRequest, NextResponse } from "next/server";

import { pick, tapeGet } from "../proxy";

// OPT → TAPE · HEDGE CHECK (backend/analytics/tape_flow.py). Reads stored days only.
export async function GET(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const symbol = searchParams.get("symbol");
  if (!symbol) return NextResponse.json({ error: "symbol is required" }, { status: 400 });
  return tapeGet(
    `/api/tape/${encodeURIComponent(symbol.toUpperCase())}/hedge-test`,
    pick(searchParams, ["bar", "days", "flow", "gex", "source"]),
    true
  );
}
