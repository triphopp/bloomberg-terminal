import { backendCatchAll } from "@/lib/backend-proxy";

// The loans of PORT → CASH: /, /preview, /{id} and its draw, payment, check, rate, events.
const proxy = backendCatchAll("/api/v2/portfolio/loans", { timeoutMs: 30_000 });

export { proxy as GET, proxy as POST, proxy as PUT, proxy as DELETE };
