// The slips waiting on ENTRY when several screenshots are picked at once as
// separate orders. They are read one at a time, the next only once the one
// before is saved or skipped — so the read's duplicate check already sees the
// order just booked, and the form never holds two slips at once.

export interface SlipQueue<T> {
  /** Not read yet, in the order they were picked. */
  waiting: T[];
  /** 1-based place of the slip on screen; 0 = no queue. */
  at: number;
  total: number;
}

export const NO_QUEUE: SlipQueue<never> = { waiting: [], at: 0, total: 0 };

/** More than this at once is cut — a phone gallery selection can be long. */
export const MAX_QUEUE = 20;

/** Several pictures picked together: the first is read now, the rest wait. */
export function startQueue<T>(items: T[]): {
  first: T | null;
  queue: SlipQueue<T>;
  dropped: number;
} {
  const kept = items.slice(0, MAX_QUEUE);
  const [first, ...waiting] = kept;
  if (first === undefined) return { first: null, queue: NO_QUEUE, dropped: 0 };
  return {
    first,
    queue: kept.length > 1 ? { waiting, at: 1, total: kept.length } : NO_QUEUE,
    dropped: items.length - kept.length,
  };
}

/** The slip on screen was saved or skipped: the next one, or the queue is done. */
export function advanceQueue<T>(q: SlipQueue<T>): { next: T | null; queue: SlipQueue<T> } {
  const [next, ...waiting] = q.waiting;
  if (next === undefined) return { next: null, queue: NO_QUEUE };
  return { next, queue: { waiting, at: q.at + 1, total: q.total } };
}
