import { NextResponse } from "next/server";

import { cleanError, fileError } from "@/lib/error-log";

const MAX_BODY = 32_000;

/**
 * What broke in the browser (`components/ceres/lib/report-error.ts`). A crash used to
 * be said in that tab's console only, and was gone with the tab. One line here
 * (`logs/frontend.log`), and the whole of it in `logs/errors.jsonl`.
 */
export async function POST(request: Request) {
  let raw: unknown = null;
  try {
    const text = await request.text();
    if (text.length <= MAX_BODY) raw = JSON.parse(text);
  } catch {
    /* not ours: refused below */
  }
  const error = cleanError(raw);
  if (!error) return NextResponse.json({ error: "Not an error report" }, { status: 400 });
  console.error(`[page] ${error.kind} in ${error.where ?? "page"}: ${error.message}`);
  await fileError(error);
  return new NextResponse(null, { status: 204 });
}
