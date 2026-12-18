/**
 * Black-Scholes Greeks of one contract (r continuous, no dividend), shared by the options
 * workbench (`views/options-tab.tsx`: strategy Greeks) and the vol-surface heatmap
 * (`views/options/svi-surface-heatmap.tsx`). Moved out of options-tab.tsx unchanged (2026-12-09).
 */

/** Calendar days from `now` (a saved chain's moment, else this one) to 16:00 local on the
 *  expiry date, never negative. */
export function daysToExpiry(expiryStr: string, now = new Date()): number {
  const exp = new Date(`${expiryStr}T16:00:00`);
  return Math.max(0, (exp.getTime() - now.getTime()) / 86_400_000);
}

export function normCDF(x: number): number {
  const a1 = 0.254829592;
  const a2 = -0.284496736;
  const a3 = 1.421413741;
  const a4 = -1.453152027;
  const a5 = 1.061405429;
  const p = 0.3275911;
  const sign = x < 0 ? -1 : 1;
  const t = 1 / (1 + p * Math.abs(x));
  const y = 1 - ((((a5 * t + a4) * t + a3) * t + a2) * t + a1) * t * Math.exp(-x * x);
  return 0.5 * (1 + sign * y);
}
export function normPDF(x: number): number {
  return Math.exp(-0.5 * x * x) / Math.sqrt(2 * Math.PI);
}
export function bsD1(S: number, K: number, T: number, r: number, sig: number) {
  return (Math.log(S / K) + (r + 0.5 * sig * sig) * T) / (sig * Math.sqrt(T));
}
export function bsDelta(
  S: number,
  K: number,
  T: number,
  r: number,
  sig: number,
  type: "call" | "put"
): number {
  if (T <= 0 || sig <= 0 || K <= 0) return type === "call" ? (S > K ? 1 : 0) : S < K ? -1 : 0;
  const d = bsD1(S, K, T, r, sig);
  return type === "call" ? normCDF(d) : normCDF(d) - 1;
}
export function bsGamma(S: number, K: number, T: number, r: number, sig: number): number {
  if (T <= 0 || sig <= 0 || K <= 0) return 0;
  return normPDF(bsD1(S, K, T, r, sig)) / (S * sig * Math.sqrt(T));
}
export function bsTheta(
  S: number,
  K: number,
  T: number,
  r: number,
  sig: number,
  type: "call" | "put"
): number {
  if (T <= 0 || sig <= 0 || K <= 0) return 0;
  const d1v = bsD1(S, K, T, r, sig);
  const d2v = d1v - sig * Math.sqrt(T);
  const base = -(S * normPDF(d1v) * sig) / (2 * Math.sqrt(T));
  return type === "call"
    ? (base - r * K * Math.exp(-r * T) * normCDF(d2v)) / 365
    : (base + r * K * Math.exp(-r * T) * normCDF(-d2v)) / 365;
}
export function bsVega(S: number, K: number, T: number, r: number, sig: number): number {
  if (T <= 0 || sig <= 0 || K <= 0) return 0;
  return (S * normPDF(bsD1(S, K, T, r, sig)) * Math.sqrt(T)) / 100;
}
