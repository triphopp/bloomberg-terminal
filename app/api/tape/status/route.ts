import type { NextRequest } from "next/server";

import { pick, tapeGet } from "../proxy";

// OPT → TAPE: which sessions of a symbol are held, and what the archive loop is doing (backend/sip_archive.py).
export async function GET(req: NextRequest) {
  return tapeGet("/api/tape/status", pick(req.nextUrl.searchParams, ["symbol"]));
}
