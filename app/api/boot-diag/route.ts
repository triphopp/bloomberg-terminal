import { NextResponse } from "next/server";

import { fileError } from "@/lib/error-log";

const MAX_BODY = 32_000;

/**
 * Sink for the boot watchdog (`app/boot-watchdog.tsx`).
 *
 * When the terminal fails to mount the interesting state — was the document
 * prerendered, which scripts never finished, what the browser was doing — only
 * exists in that tab, and the watchdog reloads the page a moment later, taking
 * the console with it. Beaconing it here puts it in the server output
 * (`logs/frontend.log`) and in `logs/errors.jsonl`, so a stall that happens while
 * nobody is watching is still diagnosable afterwards.
 *
 * In `next start` too (2026-12-27): it answered 404 there, and that is what the
 * launcher runs by default, so no stall of the daily app was ever written down.
 */
export async function POST(request: Request) {
  let text = "";
  try {
    text = (await request.text()).slice(0, MAX_BODY);
  } catch {
    /* an empty report still says that a page did not mount */
  }
  let why = "unknown";
  try {
    why = String(JSON.parse(text).why ?? why);
  } catch {
    /* not JSON: kept as it came */
  }
  // One line whatever was sent, so a report cannot write lines of its own.
  console.warn("[boot-diag]", JSON.stringify(text));
  await fileError({
    kind: "boot",
    where: "boot",
    message: `terminal did not mount (${why.slice(0, 80)})`,
    stack: text.slice(0, 6000),
  });
  return new NextResponse(null, { status: 204 });
}
