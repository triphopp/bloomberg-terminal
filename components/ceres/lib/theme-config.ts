import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

// ── Color Tokens ──────────────────────────────────────────────────────────────
//
// Single source of truth for all ceres colors.
// Views should reference tokens by name — never hardcode hex values inline.
//
// Migration note:
//   Old name        → New name
//   colors.surface  → colors.surface  (unchanged)
//   colors.background → still works (alias for colors.bg)

export interface ThemeColors {
  // Backgrounds
  bg: string;
  background: string; // alias for bg — backward compat
  surface: string;
  surfaceDeep: string;
  bgHover: string;
  bgSelected: string;

  // Borders
  border: string;
  borderMid: string;
  borderFaint: string;

  // Text
  text: string;
  textSecondary: string;
  textDimmed: string;
  textDisabled: string;

  // Accent
  accent: string;
  accentSelected: string;
  accentBlue: string;
  accentWarn: string;

  // Status: real-time tickers (bright, high contrast)
  positive: string;
  negative: string;

  // Status: summary / aggregate (softer)
  positiveAlt: string;
  negativeAlt: string;
  positiveMuted: string;
  negativeMuted: string;

  // Specialised
  priceValue: string;
  sparklineGray: string;
  volumeHigh: string;
  volumeAvg: string;
  volumeLow: string;

  // Legacy
  header: string;
}

const dark: ThemeColors = {
  bg: "#000000",
  background: "#000000", // alias
  surface: "#0d0d0d",
  surfaceDeep: "#050505",
  bgHover: "#111111",
  bgSelected: "#0a1628",

  border: "#1f1f1f",
  borderMid: "#222222",
  borderFaint: "#0f0f0f",

  text: "#ffffff",
  textSecondary: "#888888",
  textDimmed: "#555555",
  textDisabled: "#333333",

  accent: "#FF6600",
  accentSelected: "#00FFFF",
  accentBlue: "#42a5f5",
  accentWarn: "#FF6600",

  positive: "#00FF00",
  negative: "#FF0000",
  positiveAlt: "#4ade80",
  negativeAlt: "#f87171",
  positiveMuted: "#4CAF50",
  negativeMuted: "#F44336",

  priceValue: "#FFD700",
  sparklineGray: "#666666",
  volumeHigh: "#ff990044",
  volumeAvg: "#4ade8033",
  volumeLow: "#33333344",

  header: "#000000",
};

const light: ThemeColors = {
  bg: "#f5f5f5",
  background: "#f5f5f5", // alias
  surface: "#eeeeee",
  surfaceDeep: "#e8e8e8",
  bgHover: "#dddddd",
  bgSelected: "#ddeeff",

  border: "#cccccc",
  borderMid: "#bbbbbb",
  borderFaint: "#e0e0e0",

  text: "#111111",
  textSecondary: "#666666",
  textDimmed: "#999999",
  textDisabled: "#bbbbbb",

  accent: "#e68a00",
  accentSelected: "#0088cc",
  accentBlue: "#1565c0",
  accentWarn: "#f57c00",

  positive: "#2e7d32",
  negative: "#c62828",
  positiveAlt: "#388e3c",
  negativeAlt: "#d32f2f",
  positiveMuted: "#2e7d32",
  negativeMuted: "#c62828",

  priceValue: "#5d4e00",
  sparklineGray: "#888888",
  volumeHigh: "#e6890044",
  volumeAvg: "#2e7d3233",
  volumeLow: "#cccccc44",

  header: "#e8e8e8",
};

export const ceresColors = { dark, light };

// ── Component Style Presets ───────────────────────────────────────────────────
//
// Pre-built inline style objects for common terminal UI patterns.
// Usage:
//   const { styles } = useTheme();
//   <div style={styles.panelHeader}>...</div>
//
// Change a token above → every component using these presets updates.
