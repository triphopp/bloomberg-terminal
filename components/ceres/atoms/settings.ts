import { atom } from "jotai";
import { DEFAULT_LAYOUT, type LayoutSettings } from "../lib/mkt-layout";

/** The groups of backend/app_settings.py, by id. */
export type SettingsGroup =
  | "ai"
  | "risk"
  | "alerts"
  | "google"
  | "background"
  | "data"
  | "advanced";

export type SettingsSection = SettingsGroup | "layout" | "chart" | "keys" | "elsewhere";

/** The SETTINGS window (settings/SettingsWindow.tsx): the section it shows, null = shut. */
export const settingsAtom = atom<SettingsSection | null>(null);

/** MKT's panels, read from this browser by MarketView and by the window. */
export const mktLayoutAtom = atom<LayoutSettings>(DEFAULT_LAYOUT);
