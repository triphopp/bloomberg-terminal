import { atom } from "jotai";

/**
 * The app header's place for the MKT chart's symbol and price.
 *
 * The header owns the element, MKT draws into it with a portal: the quote row
 * stays part of MarketView (its state, its handlers) and only its position on
 * the page moves. The element is mounted on every view and hidden off MKT, so
 * leaving and coming back never moves the row and never resizes the chart.
 */
export const mktHeaderSlotAtom = atom<HTMLElement | null>(null);
