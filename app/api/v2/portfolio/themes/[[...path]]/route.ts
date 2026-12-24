import { backendCatchAll } from "@/lib/backend-proxy";

// The themes of ANALYTICS → ROTATION and what is in them: /, /symbol, /sector.
const proxy = backendCatchAll("/api/v2/portfolio/themes", { timeoutMs: 15_000 });

export { proxy as GET, proxy as POST, proxy as PUT, proxy as DELETE };
