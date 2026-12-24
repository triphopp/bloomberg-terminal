import { backendProxy } from "@/lib/backend-proxy";
export async function DELETE(
  req: Request,
  { params }: { params: Promise<{ account_id: string; symbol: string }> }
) {
  const { account_id, symbol } = await params;
  return backendProxy(
    req,
    `/api/v2/portfolio/cost-overrides/${encodeURIComponent(account_id)}/${encodeURIComponent(symbol)}`,
    { timeoutMs: 10_000 }
  );
}
