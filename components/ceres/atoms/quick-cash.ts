import { atom } from "jotai";

/** The money form over any view (core/quick-cash.tsx). null = closed; `text` =
 *  the line typed in the search box, read into the form ("" = an empty form). */
export const quickCashAtom = atom<{ text: string } | null>(null);

/** Goes up after each write made there, for a page that keeps its own rows. */
export const cashWrittenAtom = atom(0);
