// What became of a CASH write. A request can end three ways, not two: saved,
// refused with a reason, or no answer at all — the proxy gives up while the
// backend may still commit. Every form reads the same three, so none of them can
// close on a failure, and "no answer" never reads as "not saved".

import { apiErrorMessage } from "../../../../lib/ledger-correction.ts";

export type WriteResult =
  | { status: "done"; body: Record<string, unknown> }
  | { status: "refused"; http: number; message: string; body: Record<string, unknown> }
  | { status: "unknown"; message: string };

/** True because every write is safe to repeat: a new entry carries its form's id
 *  (`request_id`), an edit and a delete say the same thing twice. */
export const NO_ANSWER =
  "No answer from the backend, so this may or may not be saved. Press again: it will not be booked twice.";

/** Statuses the proxy or the network gives, never the route itself. */
const NO_ANSWER_STATUS = new Set([502, 503, 504]);

export function readWrite(method: string, http: number, text: string): WriteResult {
  if (NO_ANSWER_STATUS.has(http)) return { status: "unknown", message: NO_ANSWER };
  let body: Record<string, unknown> = {};
  try {
    const parsed: unknown = JSON.parse(text);
    if (parsed && typeof parsed === "object") body = parsed as Record<string, unknown>;
  } catch {
    // Saved or not, the status says; a body that is not JSON has nothing to add.
  }
  if (http >= 200 && http < 300) return { status: "done", body };
  // Deleting what is already gone is what was asked for.
  if (method === "DELETE" && http === 404) return { status: "done", body };
  return { status: "refused", http, message: apiErrorMessage(http, text), body };
}

/** What the server asks before it keeps figures that look like a slip (409 `confirm`); null = nothing. */
export function questionOf(r: WriteResult): string | null {
  if (r.status !== "refused" || r.http !== 409) return null;
  return (r.body.detail as { code?: unknown } | undefined)?.code === "confirm" ? r.message : null;
}

export async function sendWrite(
  url: string,
  method: "POST" | "PUT" | "PATCH" | "DELETE",
  body?: unknown
): Promise<WriteResult> {
  try {
    const r = await fetch(url, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    return readWrite(method, r.status, await r.text());
  } catch {
    return { status: "unknown", message: NO_ANSWER };
  }
}

/**
 * The name a form gives its entry when it opens, sent with every press of SAVE
 * and used as the row's id: the second press finds the row the first one made.
 * `crypto.randomUUID` is missing on a page opened over the LAN (plain http).
 */
export function newRequestId(source: Pick<Crypto, "getRandomValues"> = crypto): string {
  const b = source.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const hex = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return [8, 12, 16, 20, 32].map((end, i, ends) => hex.slice(i ? ends[i - 1] : 0, end)).join("-");
}

/** Where a transfer starts from: the account on screen, and another one. */
export function transferAccounts(
  ids: readonly string[],
  onScreen: string
): { from_account_id: string; to_account_id: string } {
  const from = ids.includes(onScreen) ? onScreen : (ids[0] ?? "");
  return { from_account_id: from, to_account_id: ids.find((id) => id !== from) ?? from };
}
