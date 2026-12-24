import { backendProxy } from "@/lib/backend-proxy";
export async function POST(
  req: Request,
  { params }: { params: Promise<{ id: string; tagId: string }> }
) {
  const { id, tagId } = await params;
  return backendProxy(
    req,
    `/api/pins/assets/${encodeURIComponent(id)}/tags/${encodeURIComponent(tagId)}`,
    { timeoutMs: 10_000 }
  );
}

export async function DELETE(
  req: Request,
  { params }: { params: Promise<{ id: string; tagId: string }> }
) {
  const { id, tagId } = await params;
  return backendProxy(
    req,
    `/api/pins/assets/${encodeURIComponent(id)}/tags/${encodeURIComponent(tagId)}`,
    { timeoutMs: 10_000 }
  );
}
