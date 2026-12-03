import { randomBytes } from "node:crypto";
import { NextResponse } from "next/server";

import { type Snapshot, TTL_MS, validSnapshot } from "@/lib/storage-handoff";

/**
 * Carries the browser's saved settings from the app's old host to its new one
 * (lib/storage-handoff.ts). Not a backend proxy: the snapshot never leaves this
 * Next server. POST keeps it under a random ticket for a few minutes; GET with
 * the ticket returns it once and forgets it. proxy.ts already refuses a POST
 * from any page but the app's own, and another site cannot read a GET answer.
 */

const held = new Map<string, { items: Snapshot; until: number }>();

function sweep(now: number) {
  for (const [ticket, entry] of held) if (entry.until < now) held.delete(ticket);
}

export async function POST(req: Request) {
  const items = validSnapshot(await req.json().catch(() => null));
  if (!items)
    return NextResponse.json(
      { error: "expected { key: string } under the size cap" },
      { status: 400 }
    );
  const now = Date.now();
  sweep(now);
  const ticket = randomBytes(16).toString("hex");
  held.set(ticket, { items, until: now + TTL_MS });
  return NextResponse.json({ ticket, keys: Object.keys(items).length });
}

export async function GET(req: Request) {
  const ticket = new URL(req.url).searchParams.get("ticket") ?? "";
  sweep(Date.now());
  const entry = held.get(ticket);
  if (!entry) return NextResponse.json({ error: "unknown or expired ticket" }, { status: 404 });
  held.delete(ticket);
  return NextResponse.json({ items: entry.items }, { headers: { "Cache-Control": "no-store" } });
}
