import { atom } from "jotai";

/** The topics NEWS → MACRO is reading, for the tape at the bottom of the shell.
 *  null = the tab has not been opened since the page loaded: read the saved list. */
export const macroTopicsAtom = atom<string[] | null>(null);
