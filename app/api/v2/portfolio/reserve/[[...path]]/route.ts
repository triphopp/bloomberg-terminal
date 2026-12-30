import { backendCatchAll } from "@/lib/backend-proxy";

// The cash kept back for the loans (PORT → CASH → Reserve): /, /preview, /settings, /moves.
const proxy = backendCatchAll("/api/v2/portfolio/reserve", { timeoutMs: 30_000 });

export { proxy as GET, proxy as POST, proxy as PUT };
