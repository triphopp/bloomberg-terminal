import { PYTHON_API } from "@/lib/constants";
import { type NextRequest, NextResponse } from "next/server";

export async function DELETE(_req: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  try {
    const res = await fetch(`${PYTHON_API}/api/options/positions/${id}`, {
      method: "DELETE",
      signal: AbortSignal.timeout(10_000),
    });
    // The refusal travels as it is: the screen shows the reason.
    return NextResponse.json(await res.json(), { status: res.status });
  } catch (e) {
    return NextResponse.json({ error: String(e) }, { status: 502 });
  }
}
