/**
 * Moving the browser's saved settings from the app's old host to its new one.
 *
 * The app was served at `bloomberg.localhost` until the rename to ceres
 * (2026-12-03) and is now `ceres.localhost`. A browser keeps localStorage per
 * origin, so the new host starts with none of what the user set up (column
 * sets, chart windows, the MARKET MONITOR board, pinned assets …) although it
 * is the same app on the same port.
 *
 * Nothing on the page can read another origin's storage, so the old host sends
 * it: a page opened at the old host posts its localStorage to this app's own
 * server (`/api/storage-handoff`, held in memory a few minutes, read once) and
 * goes on to the new host with the ticket in the address. The new host copies
 * in every key it does not have yet — what was already set there wins — and
 * remembers that it is done. Opening the new host first bounces once through
 * the old one to collect it. Nothing is deleted on the old host.
 *
 * Pure helpers, tested in `lib/__tests__/storage-handoff.test.ts`; the page
 * side is `app/storage-handoff.tsx`.
 */

export const LEGACY_HOST = "bloomberg.localhost";
export const HOST = "ceres.localhost";
/** Query parameter carrying the ticket (or `none`) to the new host. */
export const PARAM = "handoff";
/** Set on the new host once a hand-over has been taken, whatever it held. */
export const DONE_KEY = "ceres_storage_handoff";
/** How long the server keeps a posted snapshot. */
export const TTL_MS = 5 * 60_000;
/** Refused above this (characters, keys and values together). */
export const MAX_CHARS = 20_000_000;

export type Snapshot = Record<string, string>;

export type Step =
  | { kind: "ready" }
  /** Old host: post the snapshot, then go to the new host. */
  | { kind: "send" }
  /** New host, ticket in the address: fetch it and copy it in. */
  | { kind: "take"; ticket: string }
  /** New host, the old one had nothing to give: just remember it. */
  | { kind: "done" }
  /** New host, never handed over: collect from the old host first. */
  | { kind: "collect"; url: string };

interface Where {
  hostname: string;
  port: string;
  pathname: string;
  search: string;
  hash: string;
}

/** What the page at `loc` should do before the terminal mounts. */
export function nextStep(loc: Where, handedOver: boolean): Step {
  if (loc.hostname === LEGACY_HOST) return { kind: "send" };
  if (loc.hostname !== HOST) return { kind: "ready" };
  const ticket = new URLSearchParams(loc.search).get(PARAM);
  if (ticket === "none") return { kind: "done" };
  if (ticket) return { kind: "take", ticket };
  if (handedOver) return { kind: "ready" };
  return { kind: "collect", url: urlOn(LEGACY_HOST, loc, null) };
}

/** The same page on `host` (same port, path and hash), with `ticket` set or the parameter removed. */
export function urlOn(host: string, loc: Where, ticket: string | null): string {
  const params = new URLSearchParams(loc.search);
  if (ticket) params.set(PARAM, ticket);
  else params.delete(PARAM);
  const q = params.toString();
  return `http://${host}${loc.port ? `:${loc.port}` : ""}${loc.pathname}${q ? `?${q}` : ""}${loc.hash}`;
}

/** The keys of `incoming` the new host does not have yet. */
export function toImport(existing: (key: string) => string | null, incoming: Snapshot): Snapshot {
  const out: Snapshot = {};
  for (const [k, v] of Object.entries(incoming)) {
    if (typeof v === "string" && existing(k) === null) out[k] = v;
  }
  return out;
}

/** A posted body the server accepts: string keys to string values, under MAX_CHARS. */
export function validSnapshot(body: unknown): Snapshot | null {
  if (!body || typeof body !== "object" || Array.isArray(body)) return null;
  let size = 0;
  const out: Snapshot = {};
  for (const [k, v] of Object.entries(body as Record<string, unknown>)) {
    if (typeof v !== "string") return null;
    size += k.length + v.length;
    if (size > MAX_CHARS) return null;
    out[k] = v;
  }
  return out;
}
