import { atom } from "jotai";

/** The record panel over any view (core/quick-cash.tsx). null = closed; `tab` =
 *  what it opens on (money unless said); `text` = the line typed in the search
 *  box, read into the money form ("" = an empty form). */
export const quickCashAtom = atom<{ text: string; tab?: "money" | "trade" } | null>(null);

/** Goes up after each write made there (cash or a trade), for a page that keeps its own rows. */
export const cashWrittenAtom = atom(0);
