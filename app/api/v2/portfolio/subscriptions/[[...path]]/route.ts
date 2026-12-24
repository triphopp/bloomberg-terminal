import { backendCatchAll } from "@/lib/backend-proxy";

// The subscription tracker of PORT → CASH: /, /preview, /{id}, /{id}/renew, /{id}/cancel, /{id}/resume.
const proxy = backendCatchAll("/api/v2/portfolio/subscriptions", { timeoutMs: 30_000 });

export { proxy as GET, proxy as POST, proxy as PUT, proxy as DELETE };
