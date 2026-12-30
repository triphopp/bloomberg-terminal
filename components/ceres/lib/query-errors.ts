/**
 * What the app does with a failed read or write besides what its own component shows
 * (`providers/query-client-provider.tsx` calls both for every query and mutation).
 *
 * A read that failed is said where its data would stand: only the panel knows that
 * "none" and "not known" are different there. What is done here is the rest:
 *
 *   - `failedText`: a write whose component shows nothing names itself in
 *     `meta: { failed: "The alert was not acknowledged" }` and gets a toast. Without it
 *     the button simply did nothing (ACK, sync, provider switch, until 2026-12-28).
 *     `lib/__tests__/query-errors.test.ts` fails on a useMutation that shows nothing.
 *   - `isOurBug`: a fault in our code inside a queryFn (a field that is not there) looks
 *     like a request that failed. It goes to logs/errors.jsonl.
 */

import { ApiError, errorText } from "./api.ts";

export type MutationMeta = { failed?: string };

/** What the browsers say when there was no answer at all: the network or the backend. */
const NO_ANSWER = /failed to fetch|networkerror|load failed|fetch failed|network request failed/i;

/** The toast of a write that failed, or null when its component shows it. */
export function failedText(meta: MutationMeta | undefined, error: unknown): string | null {
  return meta?.failed ? `${meta.failed} — ${errorText(error) ?? "no answer"}` : null;
}

/** An exception of our own code, not a refused, cancelled or unanswered request. */
export function isOurBug(error: unknown): boolean {
  if (error instanceof ApiError) return error.status === 0; // answered, and not in JSON
  if (!(error instanceof Error) || NO_ANSWER.test(error.message)) return false;
  return ["TypeError", "ReferenceError", "RangeError", "SyntaxError"].includes(error.name);
}
